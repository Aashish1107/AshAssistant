package server

import (
	"encoding/json"
	"errors"
	"net/http"
	"os"
	"strconv"
	"strings"
	"time"
)

func (s *Server) routes() {
	m := http.NewServeMux()
	m.HandleFunc("GET /api/info", s.info)
	m.HandleFunc("POST /api/seed", s.seed)
	m.HandleFunc("GET /api/changes", s.changesFeed)
	m.HandleFunc("GET /api/docs", s.listDocs)
	m.HandleFunc("POST /api/docs", s.createDoc)
	m.HandleFunc("GET /api/docs/{id}", s.getDoc)
	m.HandleFunc("PATCH /api/docs/{id}", s.renameDoc)
	m.HandleFunc("DELETE /api/docs/{id}", s.deleteDoc)
	m.HandleFunc("GET /api/docs/{id}/content", s.getContent)
	m.HandleFunc("PUT /api/docs/{id}/content", s.putContent)
	m.HandleFunc("POST /api/docs/{id}/restore", s.restoreDoc)
	m.HandleFunc("POST /api/docs/{id}/copy", s.copyDoc)
	m.HandleFunc("POST /api/docs/{id}/lock", s.acquireLock)
	m.HandleFunc("POST /api/docs/{id}/lock/heartbeat", s.heartbeat)
	m.HandleFunc("POST /api/docs/{id}/lock/release", s.releaseLock)
	m.HandleFunc("GET /api/docs/{id}/versions", s.listVersions)
	m.HandleFunc("GET /api/docs/{id}/versions/{v}", s.getVersion)
	m.HandleFunc("POST /api/docs/{id}/versions/{v}/restore", s.restoreVersion)
	m.HandleFunc("POST /api/assets", s.uploadAsset)
	m.HandleFunc("GET /assets/{name}", s.getAsset)
	m.HandleFunc("/api/", func(w http.ResponseWriter, r *http.Request) {
		writeError(w, r, http.StatusNotFound, "not_found", "No such API endpoint.", nil)
	})
	m.Handle("/", s.static)
	s.mux = m
}

// storeError turns storage errors into HTTP answers. It returns false if
// there was no error.
func storeError(w http.ResponseWriter, r *http.Request, err error) bool {
	switch {
	case err == nil:
		return false
	case errors.Is(err, ErrNotFound):
		writeError(w, r, http.StatusNotFound, "not_found", "That file doesn't exist.", nil)
	case errors.Is(err, ErrDeleted):
		writeError(w, r, http.StatusGone, "deleted", "That file is in the trash.", nil)
	default:
		writeError(w, r, http.StatusInternalServerError, "server_error", "The server couldn't complete that: "+err.Error(), nil)
	}
	return true
}

func (s *Server) lockedError(w http.ResponseWriter, r *http.Request, holder *LockInfo) {
	writeError(w, r, http.StatusLocked, "locked", "Someone else is editing this file.", map[string]any{"lock": holder})
}

func (s *Server) info(w http.ResponseWriter, r *http.Request) {
	writeJSON(w, r, http.StatusOK, map[string]any{
		"app": "awfice", "mode": "shared", "version": s.cfg.Version, "host": s.host,
		"epoch": s.changes.Epoch(), "lockSeconds": int(s.cfg.LockTTL / time.Second),
	})
}

func (s *Server) seed(w http.ResponseWriter, r *http.Request) {
	claimed, err := s.store.ClaimSeed()
	if storeError(w, r, err) {
		return
	}
	writeJSON(w, r, http.StatusOK, map[string]any{"claimed": claimed})
}

// changesFeed is a long poll. It also renews the caller's editing locks
// (X-Awfice-Locks: "docID=token;docID=token"), because browsers keep this
// request going even in background tabs, where timers are slowed down.
// Locks that couldn't be renewed are reported back as "lost".
func (s *Server) changesFeed(w http.ResponseWriter, r *http.Request) {
	lost := []string{}
	for _, pair := range strings.Split(r.Header.Get("X-Awfice-Locks"), ";") {
		doc, token, ok := strings.Cut(strings.TrimSpace(pair), "=")
		if !ok || doc == "" || token == "" {
			continue
		}
		if _, _, held := s.locks.Heartbeat(doc, token); !held {
			lost = append(lost, doc)
		}
	}
	if len(lost) > 0 {
		writeJSON(w, r, http.StatusOK, map[string]any{"epoch": s.changes.Epoch(), "seq": s.changes.Seq(), "docs": []string{}, "reset": false, "lost": lost})
		return
	}
	q := r.URL.Query()
	since, _ := strconv.ParseInt(q.Get("since"), 10, 64)
	wait, _ := strconv.Atoi(q.Get("wait"))
	if wait > 30 {
		wait = 30
	}
	seq, docs, reset := s.changes.Wait(r.Context(), since, q.Get("epoch"), time.Duration(wait)*time.Second)
	if docs == nil {
		docs = []string{}
	}
	writeJSON(w, r, http.StatusOK, map[string]any{"epoch": s.changes.Epoch(), "seq": seq, "docs": docs, "reset": reset, "lost": lost})
}

func (s *Server) withLock(d Doc) Doc {
	d.Lock = s.locks.Holder(d.ID)
	return d
}

func (s *Server) listDocs(w http.ResponseWriter, r *http.Request) {
	seq := s.changes.Seq() // read first, so no change can slip between list and feed
	docs, err := s.store.List(r.URL.Query().Get("trash") == "1")
	if storeError(w, r, err) {
		return
	}
	for i := range docs {
		docs[i] = s.withLock(docs[i])
	}
	writeJSON(w, r, http.StatusOK, map[string]any{"docs": docs, "seq": seq, "epoch": s.changes.Epoch()})
}

func (s *Server) getDoc(w http.ResponseWriter, r *http.Request) {
	d, err := s.store.Get(r.PathValue("id"))
	if storeError(w, r, err) {
		return
	}
	writeJSON(w, r, http.StatusOK, s.withLock(d))
}

func (s *Server) createDoc(w http.ResponseWriter, r *http.Request) {
	body, err := readBody(w, r, maxDocBytes)
	if err != nil {
		writeError(w, r, http.StatusRequestEntityTooLarge, "too_large", "That file is too large to save.", nil)
		return
	}
	var req struct {
		Type    string          `json:"type"`
		Name    string          `json:"name"`
		Sample  bool            `json:"sample"`
		Content json.RawMessage `json:"content"`
	}
	if err := json.Unmarshal(body, &req); err != nil || !docTypes[req.Type] || len(req.Content) == 0 || req.Content[0] != '{' {
		writeError(w, r, http.StatusBadRequest, "bad_request", "Expected a type, a name and the file's content.", nil)
		return
	}
	name := cleanText(req.Name, 200)
	if name == "" {
		name = "Untitled"
	}
	content, err := s.assets.Extract(req.Content)
	if err != nil {
		s.cfg.Logf("storing pictures: %v", err)
	}
	d, err := s.store.Create(req.Type, name, content, req.Sample, author(r))
	if storeError(w, r, err) {
		return
	}
	s.changes.Bump(d.ID)
	writeJSON(w, r, http.StatusCreated, d)
}

func (s *Server) renameDoc(w http.ResponseWriter, r *http.Request) {
	var req struct {
		Name string `json:"name"`
	}
	body, err := readBody(w, r, 64<<10)
	if err != nil || json.Unmarshal(body, &req) != nil || cleanText(req.Name, 200) == "" {
		writeError(w, r, http.StatusBadRequest, "bad_request", "Expected a new name.", nil)
		return
	}
	d, err := s.store.Rename(r.PathValue("id"), cleanText(req.Name, 200))
	if storeError(w, r, err) {
		return
	}
	s.changes.Bump(d.ID)
	writeJSON(w, r, http.StatusOK, s.withLock(d))
}

func (s *Server) deleteDoc(w http.ResponseWriter, r *http.Request) {
	id := r.PathValue("id")
	if r.URL.Query().Get("purge") == "1" {
		if storeError(w, r, s.store.Purge(id)) {
			return
		}
		s.changes.Bump(id)
		w.WriteHeader(http.StatusNoContent)
		return
	}
	if holder, ok := s.locks.MayWrite(id, lockToken(r)); !ok {
		s.lockedError(w, r, holder)
		return
	}
	if storeError(w, r, s.store.Trash(id)) {
		return
	}
	s.changes.Bump(id)
	w.WriteHeader(http.StatusNoContent)
}

func (s *Server) restoreDoc(w http.ResponseWriter, r *http.Request) {
	d, err := s.store.Restore(r.PathValue("id"))
	if storeError(w, r, err) {
		return
	}
	s.changes.Bump(d.ID)
	writeJSON(w, r, http.StatusOK, d)
}

func (s *Server) copyDoc(w http.ResponseWriter, r *http.Request) {
	var req struct {
		Name string `json:"name"`
	}
	body, _ := readBody(w, r, 64<<10)
	json.Unmarshal(body, &req)
	id := r.PathValue("id")
	src, err := s.store.Get(id)
	if storeError(w, r, err) {
		return
	}
	name := cleanText(req.Name, 200)
	if name == "" {
		name = src.Name + " (copy)"
	}
	d, err := s.store.Copy(id, name, author(r))
	if storeError(w, r, err) {
		return
	}
	s.changes.Bump(d.ID)
	writeJSON(w, r, http.StatusCreated, d)
}

// writeStored sends gzip-compressed JSON as is, or unpacked for the rare
// client that doesn't accept gzip.
func writeStored(w http.ResponseWriter, r *http.Request, gz []byte) {
	h := w.Header()
	h.Set("Content-Type", "application/json; charset=utf-8")
	h.Add("Vary", "Accept-Encoding")
	if acceptsGzip(r) {
		h.Set("Content-Encoding", "gzip")
		w.Write(gz)
		return
	}
	plain, err := Gunzip(gz)
	if err != nil {
		http.Error(w, err.Error(), http.StatusInternalServerError)
		return
	}
	w.Write(plain)
}

func (s *Server) getContent(w http.ResponseWriter, r *http.Request) {
	gz, version, err := s.store.Content(r.PathValue("id"))
	if storeError(w, r, err) {
		return
	}
	etag := `"v` + strconv.FormatInt(version, 10) + `"`
	h := w.Header()
	h.Set("ETag", etag)
	h.Set("X-Awfice-Version", strconv.FormatInt(version, 10))
	h.Set("Cache-Control", "no-cache")
	if r.Header.Get("If-None-Match") == etag {
		w.WriteHeader(http.StatusNotModified)
		return
	}
	writeStored(w, r, gz)
}

func (s *Server) putContent(w http.ResponseWriter, r *http.Request) {
	id := r.PathValue("id")
	if holder, ok := s.locks.MayWrite(id, lockToken(r)); !ok {
		s.lockedError(w, r, holder)
		return
	}
	base, err := strconv.ParseInt(r.Header.Get("X-Awfice-Base"), 10, 64)
	if err != nil {
		writeError(w, r, http.StatusBadRequest, "bad_request", "Missing the version this save is based on.", nil)
		return
	}
	body, err := readBody(w, r, maxDocBytes)
	if err != nil {
		writeError(w, r, http.StatusRequestEntityTooLarge, "too_large", "That file is too large to save.", nil)
		return
	}
	if len(body) == 0 || body[0] != '{' || !json.Valid(body) {
		writeError(w, r, http.StatusBadRequest, "bad_request", "The file's content isn't valid.", nil)
		return
	}
	content, err := s.assets.Extract(body)
	if err != nil {
		s.cfg.Logf("storing pictures: %v", err)
	}
	d, err := s.store.Save(id, base, content, author(r))
	if errors.Is(err, ErrConflict) {
		writeError(w, r, http.StatusConflict, "conflict", "This file changed since you opened it.", map[string]any{"version": d.Version})
		return
	}
	if storeError(w, r, err) {
		return
	}
	s.changes.Bump(id)
	writeJSON(w, r, http.StatusOK, map[string]any{"version": d.Version, "modified": d.Modified})
}

func (s *Server) acquireLock(w http.ResponseWriter, r *http.Request) {
	id := r.PathValue("id")
	if _, err := s.store.Get(id); storeError(w, r, err) {
		return
	}
	client := clientID(r)
	if client == "" {
		writeError(w, r, http.StatusBadRequest, "bad_request", "Missing X-Awfice-Client header.", nil)
		return
	}
	token, expires, holder, ok := s.locks.Acquire(id, client, author(r), r.URL.Query().Get("takeover") == "1")
	if !ok {
		s.lockedError(w, r, holder)
		return
	}
	writeJSON(w, r, http.StatusOK, map[string]any{"token": token, "expires": expires.UnixMilli()})
}

func (s *Server) heartbeat(w http.ResponseWriter, r *http.Request) {
	expires, holder, ok := s.locks.Heartbeat(r.PathValue("id"), lockToken(r))
	if !ok {
		s.lockedError(w, r, holder)
		return
	}
	writeJSON(w, r, http.StatusOK, map[string]any{"expires": expires.UnixMilli()})
}

// releaseLock accepts the token in the body too, because browsers send it
// with navigator.sendBeacon when a tab closes, which can't set headers.
// The token itself is the proof, so this doesn't need the X-Awfice header.
func (s *Server) releaseLock(w http.ResponseWriter, r *http.Request) {
	token := lockToken(r)
	if token == "" {
		body, _ := readBody(w, r, 4<<10)
		var req struct {
			Token string `json:"token"`
		}
		if json.Unmarshal(body, &req) == nil {
			token = req.Token
		} else {
			token = strings.TrimSpace(string(body))
		}
	}
	s.locks.Release(r.PathValue("id"), token)
	w.WriteHeader(http.StatusNoContent)
}

func (s *Server) listVersions(w http.ResponseWriter, r *http.Request) {
	id := r.PathValue("id")
	if _, err := s.store.Get(id); storeError(w, r, err) {
		return
	}
	vs, err := s.store.Versions(id)
	if storeError(w, r, err) {
		return
	}
	writeJSON(w, r, http.StatusOK, map[string]any{"versions": vs})
}

func (s *Server) getVersion(w http.ResponseWriter, r *http.Request) {
	v, err := strconv.ParseInt(r.PathValue("v"), 10, 64)
	if err != nil {
		writeError(w, r, http.StatusBadRequest, "bad_request", "Bad version number.", nil)
		return
	}
	gz, err := s.store.VersionData(r.PathValue("id"), v)
	if storeError(w, r, err) {
		return
	}
	w.Header().Set("Cache-Control", "private, max-age=31536000, immutable")
	writeStored(w, r, gz)
}

func (s *Server) restoreVersion(w http.ResponseWriter, r *http.Request) {
	id := r.PathValue("id")
	v, err := strconv.ParseInt(r.PathValue("v"), 10, 64)
	if err != nil {
		writeError(w, r, http.StatusBadRequest, "bad_request", "Bad version number.", nil)
		return
	}
	if holder, ok := s.locks.MayWrite(id, lockToken(r)); !ok {
		s.lockedError(w, r, holder)
		return
	}
	gz, err := s.store.VersionData(id, v)
	if storeError(w, r, err) {
		return
	}
	content, err := Gunzip(gz)
	if storeError(w, r, err) {
		return
	}
	cur, err := s.store.Get(id)
	if storeError(w, r, err) {
		return
	}
	d, err := s.store.Save(id, cur.Version, content, author(r))
	if storeError(w, r, err) {
		return
	}
	s.changes.Bump(id)
	writeJSON(w, r, http.StatusOK, map[string]any{"version": d.Version, "modified": d.Modified})
}

var uploadExt = map[string]string{"image/png": "png", "image/jpeg": "jpg", "image/gif": "gif", "image/webp": "webp", "image/bmp": "bmp", "image/svg+xml": "svg"}

func (s *Server) uploadAsset(w http.ResponseWriter, r *http.Request) {
	ctype := strings.ToLower(strings.TrimSpace(strings.Split(r.Header.Get("Content-Type"), ";")[0]))
	ext, ok := uploadExt[ctype]
	if !ok {
		writeError(w, r, http.StatusUnsupportedMediaType, "unsupported", "Only PNG, JPEG, GIF, WebP, BMP and SVG pictures can be stored.", nil)
		return
	}
	data, err := readBody(w, r, maxAssetBytes)
	if err != nil || len(data) == 0 {
		writeError(w, r, http.StatusRequestEntityTooLarge, "too_large", "Pictures can be up to 25 MB.", nil)
		return
	}
	if ok, _ := validImage(data, ext); !ok {
		writeError(w, r, http.StatusBadRequest, "bad_request", "That file isn't the kind of picture it claims to be.", nil)
		return
	}
	name, err := s.assets.Put(data, ext)
	if storeError(w, r, err) {
		return
	}
	writeJSON(w, r, http.StatusCreated, map[string]any{"url": "/assets/" + name})
}

func (s *Server) getAsset(w http.ResponseWriter, r *http.Request) {
	p, mime, ok := s.assets.Path(r.PathValue("name"))
	if !ok {
		http.NotFound(w, r)
		return
	}
	f, err := os.Open(p)
	if err != nil {
		http.NotFound(w, r)
		return
	}
	defer f.Close()
	st, err := f.Stat()
	if err != nil {
		http.NotFound(w, r)
		return
	}
	h := w.Header()
	h.Set("Content-Type", mime)
	h.Set("Cache-Control", "public, max-age=31536000, immutable")
	// A picture opened on its own must never run scripts (SVG can contain them).
	h.Set("Content-Security-Policy", "default-src 'none'; style-src 'unsafe-inline'; sandbox")
	http.ServeContent(w, r, "", st.ModTime(), f)
}
