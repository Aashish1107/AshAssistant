package server

// SQLite storage for documents, their content and saved versions.
// Content is stored gzip-compressed so it can be sent to browsers as is.

import (
	"bytes"
	"compress/gzip"
	"crypto/rand"
	"database/sql"
	"encoding/base32"
	"errors"
	"io"
	"strings"
	"time"

	_ "modernc.org/sqlite"
)

var (
	ErrNotFound = errors.New("not found")
	ErrDeleted  = errors.New("in trash")
	ErrConflict = errors.New("version conflict")
)

const (
	snapshotEvery = 5 * time.Minute // at most one automatic version per document per 5 minutes
	keepVersions  = 50              // saved versions kept per document
)

type Doc struct {
	ID       string    `json:"id"`
	Type     string    `json:"type"`
	Name     string    `json:"name"`
	Created  int64     `json:"created"`
	Modified int64     `json:"modified"`
	Version  int64     `json:"version"`
	Sample   bool      `json:"sample,omitempty"`
	Deleted  int64     `json:"deleted,omitempty"`
	Author   string    `json:"author,omitempty"`
	Size     int64     `json:"size"`
	Lock     *LockInfo `json:"lock,omitempty"`
}

type Version struct {
	Version int64  `json:"version"`
	Saved   int64  `json:"saved"`
	Author  string `json:"author,omitempty"`
	Size    int64  `json:"size"`
}

type Store struct {
	db  *sql.DB
	now func() time.Time
}

func OpenStore(path string) (*Store, error) {
	dsn := path + "?_pragma=journal_mode(WAL)&_pragma=busy_timeout(10000)&_pragma=synchronous(NORMAL)&_pragma=foreign_keys(ON)&_txlock=immediate"
	db, err := sql.Open("sqlite", dsn)
	if err != nil {
		return nil, err
	}
	db.SetMaxOpenConns(8)
	s := &Store{db: db, now: time.Now}
	if err := s.migrate(); err != nil {
		db.Close()
		return nil, err
	}
	return s, nil
}

func (s *Store) Close() error { return s.db.Close() }

func (s *Store) migrate() error {
	_, err := s.db.Exec(`
CREATE TABLE IF NOT EXISTS documents (
  id       TEXT PRIMARY KEY,
  type     TEXT NOT NULL,
  name     TEXT NOT NULL,
  created  INTEGER NOT NULL,
  modified INTEGER NOT NULL,
  version  INTEGER NOT NULL,
  sample   INTEGER NOT NULL DEFAULT 0,
  deleted  INTEGER,
  author   TEXT NOT NULL DEFAULT '',
  size     INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS documents_by_modified ON documents(deleted, modified DESC);
CREATE TABLE IF NOT EXISTS contents (
  doc_id TEXT PRIMARY KEY REFERENCES documents(id) ON DELETE CASCADE,
  data   BLOB NOT NULL
);
CREATE TABLE IF NOT EXISTS versions (
  doc_id  TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
  version INTEGER NOT NULL,
  saved   INTEGER NOT NULL,
  author  TEXT NOT NULL DEFAULT '',
  size    INTEGER NOT NULL,
  data    BLOB NOT NULL,
  PRIMARY KEY (doc_id, version)
);
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
PRAGMA user_version = 1;`)
	return err
}

func (s *Store) ms() int64 { return s.now().UnixMilli() }

func NewID() string {
	b := make([]byte, 10)
	if _, err := rand.Read(b); err != nil {
		panic(err)
	}
	return strings.ToLower(base32.StdEncoding.WithPadding(base32.NoPadding).EncodeToString(b))
}

const docColumns = `id, type, name, created, modified, version, sample, COALESCE(deleted, 0), author, size`

type scanner interface{ Scan(dest ...any) error }

func scanDoc(row scanner) (Doc, error) {
	var d Doc
	err := row.Scan(&d.ID, &d.Type, &d.Name, &d.Created, &d.Modified, &d.Version, &d.Sample, &d.Deleted, &d.Author, &d.Size)
	if errors.Is(err, sql.ErrNoRows) {
		return d, ErrNotFound
	}
	return d, err
}

// List returns documents newest first: live ones, or those in the trash.
func (s *Store) List(trash bool) ([]Doc, error) {
	q := `SELECT ` + docColumns + ` FROM documents WHERE deleted IS NULL ORDER BY modified DESC`
	if trash {
		q = `SELECT ` + docColumns + ` FROM documents WHERE deleted IS NOT NULL ORDER BY deleted DESC`
	}
	rows, err := s.db.Query(q)
	if err != nil {
		return nil, err
	}
	defer rows.Close()
	out := []Doc{}
	for rows.Next() {
		d, err := scanDoc(rows)
		if err != nil {
			return nil, err
		}
		out = append(out, d)
	}
	return out, rows.Err()
}

func (s *Store) Get(id string) (Doc, error) {
	return scanDoc(s.db.QueryRow(`SELECT `+docColumns+` FROM documents WHERE id = ?`, id))
}

// Content returns the gzip-compressed JSON of a live document and its version.
func (s *Store) Content(id string) ([]byte, int64, error) {
	var data []byte
	var version int64
	var deleted sql.NullInt64
	err := s.db.QueryRow(`SELECT c.data, d.version, d.deleted FROM documents d JOIN contents c ON c.doc_id = d.id WHERE d.id = ?`, id).Scan(&data, &version, &deleted)
	if errors.Is(err, sql.ErrNoRows) {
		return nil, 0, ErrNotFound
	}
	if err != nil {
		return nil, 0, err
	}
	if deleted.Valid {
		return nil, 0, ErrDeleted
	}
	return data, version, nil
}

func (s *Store) Create(typ, name string, content []byte, sample bool, author string) (Doc, error) {
	now := s.ms()
	d := Doc{ID: NewID(), Type: typ, Name: name, Created: now, Modified: now, Version: 1, Sample: sample, Author: author, Size: int64(len(content))}
	gz, err := Gzip(content)
	if err != nil {
		return d, err
	}
	tx, err := s.db.Begin()
	if err != nil {
		return d, err
	}
	defer tx.Rollback()
	if _, err := tx.Exec(`INSERT INTO documents (id, type, name, created, modified, version, sample, author, size) VALUES (?, ?, ?, ?, ?, 1, ?, ?, ?)`,
		d.ID, d.Type, d.Name, d.Created, d.Modified, d.Sample, d.Author, d.Size); err != nil {
		return d, err
	}
	if _, err := tx.Exec(`INSERT INTO contents (doc_id, data) VALUES (?, ?)`, d.ID, gz); err != nil {
		return d, err
	}
	return d, tx.Commit()
}

// Save replaces a document's content if base matches its current version.
// Before the first save in a 5-minute window, the previous content is kept
// as a version so it can be restored.
func (s *Store) Save(id string, base int64, content []byte, author string) (Doc, error) {
	gz, err := Gzip(content)
	if err != nil {
		return Doc{}, err
	}
	tx, err := s.db.Begin()
	if err != nil {
		return Doc{}, err
	}
	defer tx.Rollback()
	d, err := scanDoc(tx.QueryRow(`SELECT `+docColumns+` FROM documents WHERE id = ?`, id))
	if err != nil {
		return d, err
	}
	if d.Deleted != 0 {
		return d, ErrDeleted
	}
	if base != d.Version {
		return d, ErrConflict
	}
	now := s.ms()
	var last sql.NullInt64
	if err := tx.QueryRow(`SELECT MAX(saved) FROM versions WHERE doc_id = ?`, id).Scan(&last); err != nil {
		return d, err
	}
	if !last.Valid || now-last.Int64 >= snapshotEvery.Milliseconds() {
		if _, err := tx.Exec(`INSERT OR IGNORE INTO versions (doc_id, version, saved, author, size, data)
			SELECT d.id, d.version, d.modified, d.author, d.size, c.data FROM documents d JOIN contents c ON c.doc_id = d.id WHERE d.id = ?`, id); err != nil {
			return d, err
		}
		if err := pruneVersions(tx, id); err != nil {
			return d, err
		}
	}
	d.Version++
	d.Modified = now
	d.Author = author
	d.Size = int64(len(content))
	d.Sample = false
	if _, err := tx.Exec(`UPDATE documents SET version = ?, modified = ?, author = ?, size = ?, sample = 0 WHERE id = ?`, d.Version, d.Modified, d.Author, d.Size, id); err != nil {
		return d, err
	}
	if _, err := tx.Exec(`UPDATE contents SET data = ? WHERE doc_id = ?`, gz, id); err != nil {
		return d, err
	}
	return d, tx.Commit()
}

func pruneVersions(tx *sql.Tx, id string) error {
	_, err := tx.Exec(`DELETE FROM versions WHERE doc_id = ? AND version NOT IN
		(SELECT version FROM versions WHERE doc_id = ? ORDER BY version DESC LIMIT ?)`, id, id, keepVersions)
	return err
}

// SnapshotIfNewer keeps the current content as a version when it is newer
// than the last kept version (called when someone finishes editing).
func (s *Store) SnapshotIfNewer(id string) error {
	tx, err := s.db.Begin()
	if err != nil {
		return err
	}
	defer tx.Rollback()
	res, err := tx.Exec(`INSERT INTO versions (doc_id, version, saved, author, size, data)
		SELECT d.id, d.version, d.modified, d.author, d.size, c.data FROM documents d JOIN contents c ON c.doc_id = d.id
		WHERE d.id = ? AND d.deleted IS NULL AND d.version > COALESCE((SELECT MAX(version) FROM versions WHERE doc_id = d.id), 0)`, id)
	if err != nil {
		return err
	}
	if n, _ := res.RowsAffected(); n > 0 {
		if err := pruneVersions(tx, id); err != nil {
			return err
		}
	}
	return tx.Commit()
}

func (s *Store) Versions(id string) ([]Version, error) {
	rows, err := s.db.Query(`SELECT version, saved, author, size FROM versions WHERE doc_id = ? ORDER BY version DESC`, id)
	if err != nil {
		return nil, err
	}
	defer rows.Close()
	out := []Version{}
	for rows.Next() {
		var v Version
		if err := rows.Scan(&v.Version, &v.Saved, &v.Author, &v.Size); err != nil {
			return nil, err
		}
		out = append(out, v)
	}
	return out, rows.Err()
}

func (s *Store) VersionData(id string, version int64) ([]byte, error) {
	var data []byte
	err := s.db.QueryRow(`SELECT data FROM versions WHERE doc_id = ? AND version = ?`, id, version).Scan(&data)
	if errors.Is(err, sql.ErrNoRows) {
		return nil, ErrNotFound
	}
	return data, err
}

func (s *Store) update(query string, args ...any) error {
	res, err := s.db.Exec(query, args...)
	if err != nil {
		return err
	}
	if n, _ := res.RowsAffected(); n == 0 {
		return ErrNotFound
	}
	return nil
}

func (s *Store) Rename(id, name string) (Doc, error) {
	if err := s.update(`UPDATE documents SET name = ?, modified = ? WHERE id = ? AND deleted IS NULL`, name, s.ms(), id); err != nil {
		return Doc{}, err
	}
	return s.Get(id)
}

func (s *Store) Trash(id string) error {
	return s.update(`UPDATE documents SET deleted = ? WHERE id = ? AND deleted IS NULL`, s.ms(), id)
}

func (s *Store) Restore(id string) (Doc, error) {
	if err := s.update(`UPDATE documents SET deleted = NULL, modified = ? WHERE id = ? AND deleted IS NOT NULL`, s.ms(), id); err != nil {
		return Doc{}, err
	}
	return s.Get(id)
}

// Purge permanently removes a document that is already in the trash.
func (s *Store) Purge(id string) error {
	return s.update(`DELETE FROM documents WHERE id = ? AND deleted IS NOT NULL`, id)
}

// PurgeTrash empties trash entries older than the given age.
func (s *Store) PurgeTrash(olderThan time.Duration) (int64, error) {
	res, err := s.db.Exec(`DELETE FROM documents WHERE deleted IS NOT NULL AND deleted < ?`, s.now().Add(-olderThan).UnixMilli())
	if err != nil {
		return 0, err
	}
	return res.RowsAffected()
}

func (s *Store) Copy(id, name, author string) (Doc, error) {
	src, err := s.Get(id)
	if err != nil {
		return src, err
	}
	gz, _, err := s.Content(id)
	if err != nil {
		return src, err
	}
	content, err := Gunzip(gz)
	if err != nil {
		return src, err
	}
	return s.Create(src.Type, name, content, false, author)
}

// ClaimSeed returns true exactly once per database, so sample files are
// added only on the very first visit.
func (s *Store) ClaimSeed() (bool, error) {
	res, err := s.db.Exec(`INSERT OR IGNORE INTO settings (key, value) VALUES ('seeded', '1')`)
	if err != nil {
		return false, err
	}
	n, _ := res.RowsAffected()
	return n == 1, nil
}

// Gzip compresses quickly: saves happen every time someone pauses typing,
// so speed matters more than the last few percent of size.
func Gzip(b []byte) ([]byte, error) { return gzipLevel(b, gzip.BestSpeed) }

func gzipLevel(b []byte, level int) ([]byte, error) {
	var buf bytes.Buffer
	w, _ := gzip.NewWriterLevel(&buf, level)
	if _, err := w.Write(b); err != nil {
		return nil, err
	}
	if err := w.Close(); err != nil {
		return nil, err
	}
	return buf.Bytes(), nil
}

func Gunzip(b []byte) ([]byte, error) {
	r, err := gzip.NewReader(bytes.NewReader(b))
	if err != nil {
		return nil, err
	}
	defer r.Close()
	return io.ReadAll(r)
}
