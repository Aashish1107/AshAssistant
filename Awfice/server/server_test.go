package server

import (
	"bytes"
	"compress/gzip"
	"encoding/base64"
	"encoding/json"
	"io"
	"net/http"
	"net/http/httptest"
	"os"
	"strconv"
	"strings"
	"testing"
	"testing/fstest"
	"time"
)

// A 1×1 PNG.
const pngB64 = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="

type harness struct {
	t   *testing.T
	srv *Server
	ts  *httptest.Server
}

func newHarness(t *testing.T, ttl time.Duration) *harness {
	t.Helper()
	static := fstest.MapFS{
		"index.html":  {Data: []byte("<!doctype html><title>Awfice</title>")},
		"js/core.js":  {Data: []byte(strings.Repeat("console.log('awfice');\n", 200))},
		"css/a.css":   {Data: []byte("body{}")},
		"server/x.go": {Data: []byte("package secret")},
	}
	srv, err := New(Config{DataDir: t.TempDir(), Static: static, Version: "test", LockTTL: ttl, Logf: t.Logf})
	if err != nil {
		t.Fatal(err)
	}
	ts := httptest.NewServer(srv)
	t.Cleanup(func() { ts.Close(); srv.Close() })
	return &harness{t: t, srv: srv, ts: ts}
}

type resp struct {
	status int
	header http.Header
	body   []byte
}

func (r resp) json(t *testing.T) map[string]any {
	t.Helper()
	var m map[string]any
	if err := json.Unmarshal(r.body, &m); err != nil {
		t.Fatalf("bad JSON (%d): %s", r.status, r.body)
	}
	return m
}

// do sends a request as the Awfice app would. hdr adds or overrides headers.
func (h *harness) do(method, path string, body []byte, hdr map[string]string) resp {
	h.t.Helper()
	req, _ := http.NewRequest(method, h.ts.URL+path, bytes.NewReader(body))
	req.Header.Set("X-Awfice", "1")
	req.Header.Set("X-Awfice-Client", "client-a")
	req.Header.Set("X-Awfice-Name", "Asha")
	for k, v := range hdr {
		if v == "" {
			req.Header.Del(k)
		} else {
			req.Header.Set(k, v)
		}
	}
	res, err := http.DefaultTransport.RoundTrip(req) // no automatic gunzip, so we can see encodings
	if err != nil {
		h.t.Fatal(err)
	}
	defer res.Body.Close()
	b, _ := io.ReadAll(res.Body)
	if res.Header.Get("Content-Encoding") == "gzip" {
		zr, err := gzip.NewReader(bytes.NewReader(b))
		if err != nil {
			h.t.Fatal(err)
		}
		b, _ = io.ReadAll(zr)
	}
	return resp{res.StatusCode, res.Header, b}
}

// finalStatus follows redirects (Go cleans ".." out of paths by
// redirecting) and returns the status of where the request ends up.
func (h *harness) finalStatus(path string) int {
	h.t.Helper()
	for i := 0; i < 5; i++ {
		r := h.do("GET", path, nil, nil)
		if r.status < 300 || r.status >= 400 {
			return r.status
		}
		path = r.header.Get("Location")
	}
	return 0
}

func (h *harness) create(name, content string) map[string]any {
	h.t.Helper()
	body, _ := json.Marshal(map[string]any{"type": "awford", "name": name, "content": json.RawMessage(content)})
	r := h.do("POST", "/api/docs", body, nil)
	if r.status != 201 {
		h.t.Fatalf("create: %d %s", r.status, r.body)
	}
	return r.json(h.t)
}

func (h *harness) lock(id, client, name string, takeover bool) resp {
	q := ""
	if takeover {
		q = "?takeover=1"
	}
	return h.do("POST", "/api/docs/"+id+"/lock"+q, nil, map[string]string{"X-Awfice-Client": client, "X-Awfice-Name": name})
}

func (h *harness) save(id string, base int64, token, content string) resp {
	return h.do("PUT", "/api/docs/"+id+"/content", []byte(content), map[string]string{"X-Awfice-Lock": token, "X-Awfice-Base": strconv.FormatInt(base, 10)})
}

func TestCreateListAndRead(t *testing.T) {
	h := newHarness(t, time.Minute)
	if info := h.do("GET", "/api/info", nil, nil).json(t); info["app"] != "awfice" || info["mode"] != "shared" {
		t.Fatalf("info: %v", info)
	}
	d := h.create("Plan", `{"format":"awford","html":"<p>Hello</p>"}`)
	id := d["id"].(string)
	if d["version"].(float64) != 1 || d["author"] != "Asha" {
		t.Fatalf("created: %v", d)
	}
	list := h.do("GET", "/api/docs", nil, nil).json(t)
	docs := list["docs"].([]any)
	if len(docs) != 1 || docs[0].(map[string]any)["name"] != "Plan" {
		t.Fatalf("list: %v", list)
	}
	c := h.do("GET", "/api/docs/"+id+"/content", nil, map[string]string{"Accept-Encoding": "gzip"})
	if c.status != 200 || c.header.Get("Content-Encoding") != "gzip" || !strings.Contains(string(c.body), "Hello") {
		t.Fatalf("content: %d %v %s", c.status, c.header, c.body)
	}
	if c.header.Get("X-Awfice-Version") != "1" {
		t.Fatalf("version header: %v", c.header)
	}
	again := h.do("GET", "/api/docs/"+id+"/content", nil, map[string]string{"If-None-Match": c.header.Get("ETag")})
	if again.status != http.StatusNotModified {
		t.Fatalf("expected 304, got %d", again.status)
	}
	plain := h.do("GET", "/api/docs/"+id+"/content", nil, map[string]string{"Accept-Encoding": "identity"})
	if plain.header.Get("Content-Encoding") != "" || !strings.Contains(string(plain.body), "Hello") {
		t.Fatalf("plain content: %v %s", plain.header, plain.body)
	}
	if r := h.do("PATCH", "/api/docs/"+id, []byte(`{"name":"Final plan"}`), nil); r.status != 200 || r.json(t)["name"] != "Final plan" {
		t.Fatalf("rename: %d %s", r.status, r.body)
	}
}

func TestOneEditorAtATime(t *testing.T) {
	h := newHarness(t, time.Minute)
	id := h.create("Budget", `{"v":1}`)["id"].(string)

	a := h.lock(id, "client-a", "Asha", false)
	if a.status != 200 {
		t.Fatalf("lock a: %d %s", a.status, a.body)
	}
	tokenA := a.json(t)["token"].(string)

	b := h.lock(id, "client-b", "Ben", false)
	if b.status != http.StatusLocked || b.json(t)["lock"].(map[string]any)["name"] != "Asha" {
		t.Fatalf("lock b should be refused: %d %s", b.status, b.body)
	}
	if r := h.save(id, 1, "", `{"v":2}`); r.status != http.StatusLocked {
		t.Fatalf("save without lock: %d", r.status)
	}
	if r := h.do("DELETE", "/api/docs/"+id, nil, nil); r.status != http.StatusLocked {
		t.Fatalf("delete while locked by someone else: %d", r.status)
	}
	r := h.save(id, 1, tokenA, `{"v":2}`)
	if r.status != 200 || r.json(t)["version"].(float64) != 2 {
		t.Fatalf("save a: %d %s", r.status, r.body)
	}
	if r := h.save(id, 1, tokenA, `{"v":3}`); r.status != http.StatusConflict {
		t.Fatalf("stale base should conflict: %d", r.status)
	}
	if r := h.save(id, 2, tokenA, `not json`); r.status != http.StatusBadRequest {
		t.Fatalf("invalid json: %d", r.status)
	}
	// Same client asking again keeps its lock.
	if again := h.lock(id, "client-a", "Asha", false); again.json(t)["token"] != tokenA {
		t.Fatalf("re-lock by same client changed token")
	}
	// The list shows who is editing.
	doc := h.do("GET", "/api/docs/"+id, nil, nil).json(t)
	if doc["lock"].(map[string]any)["name"] != "Asha" {
		t.Fatalf("doc lock: %v", doc)
	}
	// Ben takes over; Asha's heartbeat and saves now fail.
	tb := h.lock(id, "client-b", "Ben", true)
	if tb.status != 200 {
		t.Fatalf("takeover: %d", tb.status)
	}
	tokenB := tb.json(t)["token"].(string)
	hb := h.do("POST", "/api/docs/"+id+"/lock/heartbeat", nil, map[string]string{"X-Awfice-Lock": tokenA})
	if hb.status != http.StatusLocked || hb.json(t)["lock"].(map[string]any)["name"] != "Ben" {
		t.Fatalf("old holder heartbeat: %d %s", hb.status, hb.body)
	}
	if r := h.save(id, 2, tokenA, `{"v":9}`); r.status != http.StatusLocked {
		t.Fatalf("old holder save: %d", r.status)
	}
	if r := h.do("POST", "/api/docs/"+id+"/lock/heartbeat", nil, map[string]string{"X-Awfice-Lock": tokenB}); r.status != 200 {
		t.Fatalf("new holder heartbeat: %d", r.status)
	}
	// Releasing via sendBeacon (token in the body, no X-Awfice header).
	rel := h.do("POST", "/api/docs/"+id+"/lock/release", []byte(`{"token":"`+tokenB+`"}`), map[string]string{"X-Awfice": ""})
	if rel.status != http.StatusNoContent {
		t.Fatalf("release: %d", rel.status)
	}
	if got := h.do("GET", "/api/docs/"+id, nil, nil).json(t); got["lock"] != nil {
		t.Fatalf("lock should be gone: %v", got)
	}
}

func TestLockExpires(t *testing.T) {
	h := newHarness(t, 150*time.Millisecond)
	id := h.create("Notes", `{}`)["id"].(string)
	if h.lock(id, "client-a", "Asha", false).status != 200 {
		t.Fatal("lock")
	}
	time.Sleep(250 * time.Millisecond)
	if r := h.lock(id, "client-b", "Ben", false); r.status != 200 {
		t.Fatalf("expired lock should be free: %d %s", r.status, r.body)
	}
}

func TestVersionsAndTrash(t *testing.T) {
	h := newHarness(t, time.Minute)
	id := h.create("Story", `{"text":"first"}`)["id"].(string)
	tok := h.lock(id, "client-a", "Asha", false).json(t)["token"].(string)
	h.save(id, 1, tok, `{"text":"second"}`)
	h.save(id, 2, tok, `{"text":"third"}`)
	h.do("POST", "/api/docs/"+id+"/lock/release", []byte(tok), map[string]string{"X-Awfice": ""})

	vs := h.do("GET", "/api/docs/"+id+"/versions", nil, nil).json(t)["versions"].([]any)
	if len(vs) != 2 {
		t.Fatalf("want the original and the finished version, got %v", vs)
	}
	first := vs[len(vs)-1].(map[string]any)
	if first["version"].(float64) != 1 {
		t.Fatalf("oldest kept version: %v", first)
	}
	old := h.do("GET", "/api/docs/"+id+"/versions/1", nil, nil)
	if !strings.Contains(string(old.body), "first") {
		t.Fatalf("version 1 content: %s", old.body)
	}
	if r := h.do("POST", "/api/docs/"+id+"/versions/1/restore", nil, nil); r.status != 200 || r.json(t)["version"].(float64) != 4 {
		t.Fatalf("restore: %d %s", r.status, r.body)
	}
	if c := h.do("GET", "/api/docs/"+id+"/content", nil, nil); !strings.Contains(string(c.body), "first") {
		t.Fatalf("restored content: %s", c.body)
	}
	copy := h.do("POST", "/api/docs/"+id+"/copy", []byte(`{}`), nil)
	if copy.status != 201 || copy.json(t)["name"] != "Story (copy)" {
		t.Fatalf("copy: %d %s", copy.status, copy.body)
	}

	if r := h.do("DELETE", "/api/docs/"+id, nil, nil); r.status != http.StatusNoContent {
		t.Fatalf("trash: %d", r.status)
	}
	if r := h.do("GET", "/api/docs/"+id+"/content", nil, nil); r.status != http.StatusGone {
		t.Fatalf("content of trashed file: %d", r.status)
	}
	trash := h.do("GET", "/api/docs?trash=1", nil, nil).json(t)["docs"].([]any)
	if len(trash) != 1 {
		t.Fatalf("trash list: %v", trash)
	}
	if r := h.do("POST", "/api/docs/"+id+"/restore", nil, nil); r.status != 200 {
		t.Fatalf("restore from trash: %d", r.status)
	}
	if r := h.do("DELETE", "/api/docs/"+id+"?purge=1", nil, nil); r.status != http.StatusNotFound {
		t.Fatalf("purge must only work on trashed files: %d", r.status)
	}
	h.do("DELETE", "/api/docs/"+id, nil, nil)
	if r := h.do("DELETE", "/api/docs/"+id+"?purge=1", nil, nil); r.status != http.StatusNoContent {
		t.Fatalf("purge: %d", r.status)
	}
	if r := h.do("GET", "/api/docs/"+id, nil, nil); r.status != http.StatusNotFound {
		t.Fatalf("purged file still there: %d", r.status)
	}
}

func TestPicturesAreStoredOnce(t *testing.T) {
	h := newHarness(t, time.Minute)
	content := `{"html":"<img src=\"data:image/png;base64,` + pngB64 + `\"><img src=\"data:image/png;base64,` + pngB64 + `\">"}`
	id := h.create("Pictures", content)["id"].(string)
	c := string(h.do("GET", "/api/docs/"+id+"/content", nil, nil).body)
	if strings.Contains(c, "data:image") || strings.Count(c, "/assets/") != 2 {
		t.Fatalf("pictures not extracted: %s", c)
	}
	url := c[strings.Index(c, "/assets/"):]
	url = url[:strings.Index(url, `\"`)]
	a := h.do("GET", url, nil, nil)
	png, _ := base64.StdEncoding.DecodeString(pngB64)
	if a.status != 200 || !bytes.Equal(a.body, png) || a.header.Get("Content-Type") != "image/png" || !strings.Contains(a.header.Get("Cache-Control"), "immutable") {
		t.Fatalf("asset: %d %v", a.status, a.header)
	}
	files, _ := os.ReadDir(h.srv.assets.dir)
	if len(files) != 1 {
		t.Fatalf("expected one stored picture, found %d", len(files))
	}
	up := h.do("POST", "/api/assets", png, map[string]string{"Content-Type": "image/png"})
	if up.status != 201 || up.json(t)["url"] != url {
		t.Fatalf("upload: %d %s", up.status, up.body)
	}
	if r := h.do("POST", "/api/assets", []byte("<html><script>alert(1)</script>"), map[string]string{"Content-Type": "image/png"}); r.status != http.StatusBadRequest {
		t.Fatalf("fake picture accepted: %d", r.status)
	}
	if st := h.finalStatus("/assets/../awfice.db"); st != http.StatusNotFound {
		t.Fatalf("path escape: %d", st)
	}
	svg := h.do("POST", "/api/assets", []byte(`<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>`), map[string]string{"Content-Type": "image/svg+xml"})
	got := h.do("GET", svg.json(t)["url"].(string), nil, nil)
	if !strings.Contains(got.header.Get("Content-Security-Policy"), "sandbox") {
		t.Fatalf("svg must be sandboxed: %v", got.header)
	}
}

func TestChangesFeedWakesUp(t *testing.T) {
	h := newHarness(t, time.Minute)
	first := h.do("GET", "/api/changes?since=0", nil, nil).json(t)
	epoch, seq := first["epoch"].(string), int64(first["seq"].(float64))
	done := make(chan map[string]any, 1)
	start := time.Now()
	go func() {
		done <- h.do("GET", "/api/changes?wait=10&epoch="+epoch+"&since="+strconv.FormatInt(seq, 10), nil, nil).json(t)
	}()
	time.Sleep(100 * time.Millisecond)
	id := h.create("Live", `{}`)["id"].(string)
	got := <-done
	if time.Since(start) > 3*time.Second {
		t.Fatalf("long poll didn't wake promptly")
	}
	docs := got["docs"].([]any)
	if len(docs) != 1 || docs[0] != id || got["reset"] != false {
		t.Fatalf("changes: %v", got)
	}
	if stale := h.do("GET", "/api/changes?since=5&epoch=old", nil, nil).json(t); stale["reset"] != true {
		t.Fatalf("an old epoch should reset: %v", stale)
	}
}

func TestChangesFeedRenewsLocks(t *testing.T) {
	h := newHarness(t, 300*time.Millisecond)
	id := h.create("Kept", `{}`)["id"].(string)
	tok := h.lock(id, "client-a", "Asha", false).json(t)["token"].(string)
	for i := 0; i < 4; i++ { // 4 × 150ms = longer than the 300ms lease
		time.Sleep(150 * time.Millisecond)
		r := h.do("GET", "/api/changes?since=0", nil, map[string]string{"X-Awfice-Locks": id + "=" + tok}).json(t)
		if lost := r["lost"].([]any); len(lost) != 0 {
			t.Fatalf("lock lost while being renewed: %v", r)
		}
	}
	if r := h.lock(id, "client-b", "Ben", false); r.status != http.StatusLocked {
		t.Fatalf("lock should still be Asha's: %d", r.status)
	}
	r := h.do("GET", "/api/changes?since=0", nil, map[string]string{"X-Awfice-Locks": id + "=wrong"}).json(t)
	if lost := r["lost"].([]any); len(lost) != 1 || lost[0] != id {
		t.Fatalf("a bad token should be reported lost: %v", r)
	}
}

func TestSeedClaimedOnce(t *testing.T) {
	h := newHarness(t, time.Minute)
	if h.do("POST", "/api/seed", nil, nil).json(t)["claimed"] != true {
		t.Fatal("first claim")
	}
	if h.do("POST", "/api/seed", nil, nil).json(t)["claimed"] != false {
		t.Fatal("second claim must fail")
	}
}

func TestSecurityChecks(t *testing.T) {
	h := newHarness(t, time.Minute)
	body, _ := json.Marshal(map[string]any{"type": "awford", "name": "x", "content": json.RawMessage(`{}`)})
	if r := h.do("POST", "/api/docs", body, map[string]string{"X-Awfice": ""}); r.status != http.StatusForbidden {
		t.Fatalf("missing X-Awfice header: %d", r.status)
	}
	if r := h.do("POST", "/api/docs", body, map[string]string{"Origin": "http://evil.example"}); r.status != http.StatusForbidden {
		t.Fatalf("cross-origin request: %d", r.status)
	}
	req, _ := http.NewRequest("GET", h.ts.URL+"/api/docs", nil)
	req.Host = "attacker.example"
	res, err := http.DefaultClient.Do(req)
	if err != nil {
		t.Fatal(err)
	}
	res.Body.Close()
	if res.StatusCode != http.StatusForbidden {
		t.Fatalf("unknown Host (DNS rebinding) should be refused: %d", res.StatusCode)
	}
	for host, want := range map[string]bool{"192.168.1.20:8080": true, "localhost:8080": true, "[::1]:8080": true, "evil.com": false} {
		if got := h.srv.hostAllowed(host); got != want {
			t.Errorf("hostAllowed(%q) = %v, want %v", host, got, want)
		}
	}
	if r := h.do("POST", "/api/docs", []byte(`{"type":"virus","name":"x","content":{}}`), nil); r.status != http.StatusBadRequest {
		t.Fatalf("bad type accepted: %d", r.status)
	}
}

func TestStaticFiles(t *testing.T) {
	h := newHarness(t, time.Minute)
	r := h.do("GET", "/", nil, map[string]string{"Accept-Encoding": "gzip"})
	if r.status != 200 || !strings.Contains(string(r.body), "Awfice") || !strings.Contains(r.header.Get("Content-Security-Policy"), "script-src 'self'") {
		t.Fatalf("index: %d %v", r.status, r.header)
	}
	js := h.do("GET", "/js/core.js", nil, map[string]string{"Accept-Encoding": "gzip"})
	if js.header.Get("Content-Type") != "text/javascript; charset=utf-8" || js.header.Get("Content-Encoding") != "gzip" {
		t.Fatalf("js headers: %v", js.header)
	}
	if again := h.do("GET", "/js/core.js", nil, map[string]string{"If-None-Match": js.header.Get("ETag")}); again.status != http.StatusNotModified {
		t.Fatalf("expected 304: %d", again.status)
	}
	for _, p := range []string{"/server/x.go", "/awfice.db", "/js/../server/x.go", "/js/.hidden.js"} {
		if st := h.finalStatus(p); st != http.StatusNotFound {
			t.Errorf("%s should end in 404, got %d", p, st)
		}
	}
}
