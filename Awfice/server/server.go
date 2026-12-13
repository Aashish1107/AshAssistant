// Package server is the Awfice network server: it serves the app and
// stores everyone's files in one SQLite database, with one editor per
// file at a time.
package server

import (
	"compress/gzip"
	"encoding/json"
	"errors"
	"io"
	"io/fs"
	"log"
	"net"
	"net/http"
	"net/url"
	"os"
	"path/filepath"
	"strings"
	"time"
	"unicode/utf8"
)

type Config struct {
	DataDir    string        // database and pictures
	Static     fs.FS         // the app's index.html, css/ and js/
	Dev        bool          // re-read app files on every request
	Version    string        // shown in /api/info
	LockTTL    time.Duration // how long an editor's lock lasts without a heartbeat
	AllowHosts []string      // extra host names browsers may use to reach the server
	Logf       func(format string, args ...any)
}

type Server struct {
	cfg     Config
	store   *Store
	locks   *Locks
	assets  *Assets
	changes *Changes
	static  *Static
	mux     *http.ServeMux
	host    string
	done    chan struct{}
}

const (
	maxDocBytes   = 64 << 20 // largest document accepted
	maxAssetBytes = 25 << 20 // largest picture accepted
	trashDays     = 30
)

func New(cfg Config) (*Server, error) {
	if cfg.LockTTL <= 0 {
		cfg.LockTTL = 60 * time.Second
	}
	if cfg.Logf == nil {
		cfg.Logf = log.Printf
	}
	if err := os.MkdirAll(cfg.DataDir, 0o755); err != nil {
		return nil, err
	}
	store, err := OpenStore(filepath.Join(cfg.DataDir, "awfice.db"))
	if err != nil {
		return nil, err
	}
	assets, err := NewAssets(filepath.Join(cfg.DataDir, "assets"))
	if err != nil {
		store.Close()
		return nil, err
	}
	s := &Server{cfg: cfg, store: store, assets: assets, changes: NewChanges(), static: NewStatic(cfg.Static, cfg.Dev), done: make(chan struct{})}
	s.locks = NewLocks(cfg.LockTTL)
	s.locks.OnChange = s.changes.Bump
	s.locks.OnEnd = func(doc, _ string) {
		if err := s.store.SnapshotIfNewer(doc); err != nil {
			s.cfg.Logf("keeping a version of %s: %v", doc, err)
		}
	}
	if hn, err := os.Hostname(); err == nil {
		s.host = strings.ToLower(hn)
	}
	s.routes()
	go s.housekeeping()
	return s, nil
}

func (s *Server) Close() error {
	close(s.done)
	return s.store.Close()
}

func (s *Server) housekeeping() {
	sweep := time.NewTicker(5 * time.Second)
	purge := time.NewTicker(6 * time.Hour)
	defer sweep.Stop()
	defer purge.Stop()
	s.purgeTrash()
	for {
		select {
		case <-sweep.C:
			s.locks.Sweep()
		case <-purge.C:
			s.purgeTrash()
		case <-s.done:
			return
		}
	}
}

func (s *Server) purgeTrash() {
	if n, err := s.store.PurgeTrash(trashDays * 24 * time.Hour); err != nil {
		s.cfg.Logf("emptying old trash: %v", err)
	} else if n > 0 {
		s.cfg.Logf("removed %d file(s) that were in the trash for over %d days", n, trashDays)
	}
}

// ServeHTTP checks every request before routing it:
//   - the Host must be an IP address, localhost, this computer's name or an
//     allowed name, which stops DNS-rebinding attacks from other websites;
//   - changes must come from Awfice's own pages (same Origin, X-Awfice header),
//     which stops other websites from sending requests in your browser.
func (s *Server) ServeHTTP(w http.ResponseWriter, r *http.Request) {
	if !s.hostAllowed(r.Host) {
		http.Error(w, "Awfice doesn't recognise the address "+r.Host+". Start it with -allow-host to allow this name.", http.StatusForbidden)
		return
	}
	h := w.Header()
	h.Set("X-Content-Type-Options", "nosniff")
	h.Set("Referrer-Policy", "same-origin")
	if r.Method != http.MethodGet && r.Method != http.MethodHead {
		if o := r.Header.Get("Origin"); o != "" {
			if u, err := url.Parse(o); err != nil || !strings.EqualFold(u.Host, r.Host) {
				writeError(w, r, http.StatusForbidden, "forbidden", "Requests from other websites aren't allowed.", nil)
				return
			}
		}
		if strings.HasPrefix(r.URL.Path, "/api/") && !strings.HasSuffix(r.URL.Path, "/lock/release") && r.Header.Get("X-Awfice") != "1" {
			writeError(w, r, http.StatusForbidden, "forbidden", "Missing X-Awfice header.", nil)
			return
		}
	}
	s.mux.ServeHTTP(w, r)
}

func (s *Server) hostAllowed(hostport string) bool {
	host := hostport
	if h, _, err := net.SplitHostPort(hostport); err == nil {
		host = h
	}
	host = strings.ToLower(strings.Trim(host, "[]"))
	if host == "" || net.ParseIP(host) != nil || host == "localhost" || strings.HasSuffix(host, ".localhost") {
		return true
	}
	if s.host != "" && (host == s.host || host == s.host+".local" || strings.HasPrefix(host, s.host+".")) {
		return true
	}
	for _, a := range s.cfg.AllowHosts {
		if strings.EqualFold(strings.TrimSpace(a), host) {
			return true
		}
	}
	return false
}

/* ------------------------------------------------------------------ helpers */

func acceptsGzip(r *http.Request) bool {
	return strings.Contains(r.Header.Get("Accept-Encoding"), "gzip")
}

func writeJSON(w http.ResponseWriter, r *http.Request, status int, v any) {
	b, err := json.Marshal(v)
	if err != nil {
		http.Error(w, err.Error(), http.StatusInternalServerError)
		return
	}
	h := w.Header()
	h.Set("Content-Type", "application/json; charset=utf-8")
	h.Set("Cache-Control", "no-store")
	if len(b) > 1400 && acceptsGzip(r) {
		h.Set("Content-Encoding", "gzip")
		h.Add("Vary", "Accept-Encoding")
		w.WriteHeader(status)
		gz, _ := gzip.NewWriterLevel(w, gzip.BestSpeed)
		gz.Write(b)
		gz.Close()
		return
	}
	w.WriteHeader(status)
	w.Write(b)
}

func writeError(w http.ResponseWriter, r *http.Request, status int, code, message string, extra map[string]any) {
	body := map[string]any{"error": code, "message": message}
	for k, v := range extra {
		body[k] = v
	}
	writeJSON(w, r, status, body)
}

// readBody reads a request body (gunzipping it if the browser compressed it).
func readBody(w http.ResponseWriter, r *http.Request, limit int64) ([]byte, error) {
	body := http.MaxBytesReader(w, r.Body, limit)
	var rd io.Reader = body
	if strings.EqualFold(r.Header.Get("Content-Encoding"), "gzip") {
		gz, err := gzip.NewReader(body)
		if err != nil {
			return nil, err
		}
		defer gz.Close()
		rd = io.LimitReader(gz, limit+1)
	}
	b, err := io.ReadAll(rd)
	if err == nil && int64(len(b)) > limit {
		err = errors.New("request body too large")
	}
	return b, err
}

func cleanText(s string, max int) string {
	s = strings.Map(func(r rune) rune {
		if r < 32 || r == 127 {
			return ' '
		}
		return r
	}, strings.TrimSpace(s))
	if utf8.RuneCountInString(s) > max {
		s = string([]rune(s)[:max])
	}
	return strings.TrimSpace(s)
}

// author is the display name the browser sends (people pick one; there is
// no sign-in, so it is a courtesy label, not an identity).
func author(r *http.Request) string {
	v, err := url.PathUnescape(r.Header.Get("X-Awfice-Name"))
	if err != nil {
		v = ""
	}
	if v = cleanText(v, 60); v == "" {
		v = "Someone"
	}
	return v
}

func clientID(r *http.Request) string { return cleanText(r.Header.Get("X-Awfice-Client"), 64) }

func lockToken(r *http.Request) string { return strings.TrimSpace(r.Header.Get("X-Awfice-Lock")) }

var docTypes = map[string]bool{"awford": true, "awfxel": true, "awferpoint": true}
