package server

// One editor at a time. A lock is a lease: the editor's browser renews it
// every 20 seconds, and it lapses on its own if the browser goes away.
// Locks live in memory; after a restart, editors simply take them again.

import (
	"crypto/rand"
	"encoding/hex"
	"sync"
	"time"
)

type LockInfo struct {
	Name  string `json:"name"`
	Since int64  `json:"since"`
}

type lockEntry struct {
	token, client, name string
	since, expires      time.Time
}

type Locks struct {
	mu  sync.Mutex
	m   map[string]*lockEntry
	ttl time.Duration
	now func() time.Time
	// OnChange runs when a document's lock changes hands; OnEnd when an
	// editor stops (release, expiry or takeover). Both run outside the lock.
	OnChange func(doc string)
	OnEnd    func(doc, name string)
}

func NewLocks(ttl time.Duration) *Locks {
	return &Locks{m: map[string]*lockEntry{}, ttl: ttl, now: time.Now}
}

type lockEvent struct {
	doc, endedName string
	ended          bool
}

func (l *Locks) fire(events []lockEvent) {
	for _, e := range events {
		if e.ended && l.OnEnd != nil {
			l.OnEnd(e.doc, e.endedName)
		}
		if l.OnChange != nil {
			l.OnChange(e.doc)
		}
	}
}

func info(e *lockEntry) *LockInfo {
	if e == nil {
		return nil
	}
	return &LockInfo{Name: e.name, Since: e.since.UnixMilli()}
}

// current returns the live lock for doc, dropping it if it has expired.
func (l *Locks) current(doc string, events *[]lockEvent) *lockEntry {
	e := l.m[doc]
	if e != nil && !l.now().Before(e.expires) {
		delete(l.m, doc)
		*events = append(*events, lockEvent{doc: doc, ended: true, endedName: e.name})
		return nil
	}
	return e
}

func newToken() string {
	b := make([]byte, 16)
	if _, err := rand.Read(b); err != nil {
		panic(err)
	}
	return hex.EncodeToString(b)
}

// Acquire gives the lock to client unless someone else holds it. With
// takeover, it is taken from them. Returns the holder when refused.
func (l *Locks) Acquire(doc, client, name string, takeover bool) (token string, expires time.Time, holder *LockInfo, ok bool) {
	var events []lockEvent
	defer func() { l.fire(events) }()
	l.mu.Lock()
	defer l.mu.Unlock()
	now := l.now()
	e := l.current(doc, &events)
	if e != nil && e.client == client {
		e.expires = now.Add(l.ttl)
		e.name = name
		return e.token, e.expires, nil, true
	}
	if e != nil && !takeover {
		return "", time.Time{}, info(e), false
	}
	if e != nil {
		events = append(events, lockEvent{doc: doc, ended: true, endedName: e.name})
	}
	n := &lockEntry{token: newToken(), client: client, name: name, since: now, expires: now.Add(l.ttl)}
	l.m[doc] = n
	events = append(events, lockEvent{doc: doc})
	return n.token, n.expires, nil, true
}

// Heartbeat extends the lock if token still holds it.
func (l *Locks) Heartbeat(doc, token string) (expires time.Time, holder *LockInfo, ok bool) {
	var events []lockEvent
	defer func() { l.fire(events) }()
	l.mu.Lock()
	defer l.mu.Unlock()
	e := l.current(doc, &events)
	if e == nil || e.token != token {
		return time.Time{}, info(e), false
	}
	e.expires = l.now().Add(l.ttl)
	return e.expires, nil, true
}

func (l *Locks) Release(doc, token string) bool {
	var events []lockEvent
	defer func() { l.fire(events) }()
	l.mu.Lock()
	defer l.mu.Unlock()
	e := l.current(doc, &events)
	if e == nil || e.token != token {
		return false
	}
	delete(l.m, doc)
	events = append(events, lockEvent{doc: doc, ended: true, endedName: e.name})
	return true
}

// MayWrite reports whether a request with token may change doc: either it
// holds the lock or nobody does. Otherwise it returns the holder.
func (l *Locks) MayWrite(doc, token string) (*LockInfo, bool) {
	var events []lockEvent
	defer func() { l.fire(events) }()
	l.mu.Lock()
	defer l.mu.Unlock()
	e := l.current(doc, &events)
	if e == nil || (token != "" && e.token == token) {
		return nil, true
	}
	return info(e), false
}

func (l *Locks) Holder(doc string) *LockInfo {
	var events []lockEvent
	defer func() { l.fire(events) }()
	l.mu.Lock()
	defer l.mu.Unlock()
	return info(l.current(doc, &events))
}

// Sweep drops expired locks so viewers hear about them promptly.
func (l *Locks) Sweep() {
	var events []lockEvent
	defer func() { l.fire(events) }()
	l.mu.Lock()
	defer l.mu.Unlock()
	for doc := range l.m {
		l.current(doc, &events)
	}
}
