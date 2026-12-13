package server

// Serves the Awfice app (index.html, css/, js/) with ETags, gzip and a
// strict Content-Security-Policy. Built-in files are cached in memory.

import (
	"compress/gzip"
	"crypto/sha256"
	"encoding/hex"
	"io/fs"
	"net/http"
	"path"
	"strings"
	"sync"
)

// Fixed types: on Windows, Go reads MIME types from the registry, which
// can map .js to text/plain and stop browsers from running the app.
var staticTypes = map[string]string{
	".html":  "text/html; charset=utf-8",
	".css":   "text/css; charset=utf-8",
	".js":    "text/javascript; charset=utf-8",
	".json":  "application/json",
	".svg":   "image/svg+xml",
	".png":   "image/png",
	".ico":   "image/x-icon",
	".woff2": "font/woff2",
}

const appCSP = "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; " +
	"font-src 'self' https://fonts.gstatic.com data:; img-src 'self' data: blob: http: https:; connect-src 'self'; " +
	"object-src 'none'; base-uri 'self'; frame-ancestors 'self'; form-action 'self'"

type staticFile struct {
	data, gz []byte
	etag     string
	ctype    string
}

type Static struct {
	fsys  fs.FS
	dev   bool
	mu    sync.RWMutex
	cache map[string]*staticFile
}

func NewStatic(fsys fs.FS, dev bool) *Static {
	return &Static{fsys: fsys, dev: dev, cache: map[string]*staticFile{}}
}

// allowed limits serving to the app itself, never data or source files.
func allowed(p string) bool {
	if p == "index.html" {
		return true
	}
	if !(strings.HasPrefix(p, "css/") || strings.HasPrefix(p, "js/")) {
		return false
	}
	for _, part := range strings.Split(p, "/") {
		if part == "" || strings.HasPrefix(part, ".") {
			return false
		}
	}
	_, ok := staticTypes[path.Ext(p)]
	return ok
}

func (s *Static) load(p string) (*staticFile, error) {
	if !s.dev {
		s.mu.RLock()
		f := s.cache[p]
		s.mu.RUnlock()
		if f != nil {
			return f, nil
		}
	}
	data, err := fs.ReadFile(s.fsys, p)
	if err != nil {
		return nil, err
	}
	sum := sha256.Sum256(data)
	f := &staticFile{data: data, etag: `"` + hex.EncodeToString(sum[:8]) + `"`, ctype: staticTypes[path.Ext(p)]}
	if strings.HasPrefix(f.ctype, "text/") || strings.HasSuffix(p, ".svg") || strings.HasSuffix(p, ".json") {
		// App files are compressed once, so use the strongest setting.
		if gz, err := gzipLevel(data, gzip.BestCompression); err == nil && len(gz) < len(data) {
			f.gz = gz
		}
	}
	if !s.dev {
		s.mu.Lock()
		s.cache[p] = f
		s.mu.Unlock()
	}
	return f, nil
}

func (s *Static) ServeHTTP(w http.ResponseWriter, r *http.Request) {
	if r.Method != http.MethodGet && r.Method != http.MethodHead {
		w.Header().Set("Allow", "GET, HEAD")
		http.Error(w, "method not allowed", http.StatusMethodNotAllowed)
		return
	}
	p := strings.TrimPrefix(path.Clean("/"+r.URL.Path), "/")
	if p == "" {
		p = "index.html"
	}
	if !allowed(p) {
		http.NotFound(w, r)
		return
	}
	f, err := s.load(p)
	if err != nil {
		http.NotFound(w, r)
		return
	}
	h := w.Header()
	h.Set("Content-Type", f.ctype)
	h.Set("ETag", f.etag)
	h.Set("Cache-Control", "no-cache")
	h.Set("Vary", "Accept-Encoding")
	if p == "index.html" {
		h.Set("Content-Security-Policy", appCSP)
		h.Set("X-Frame-Options", "SAMEORIGIN")
	}
	if match := r.Header.Get("If-None-Match"); match != "" && strings.Contains(match, f.etag) {
		w.WriteHeader(http.StatusNotModified)
		return
	}
	body := f.data
	if f.gz != nil && acceptsGzip(r) {
		h.Set("Content-Encoding", "gzip")
		body = f.gz
	}
	if r.Method == http.MethodHead {
		return
	}
	w.Write(body)
}
