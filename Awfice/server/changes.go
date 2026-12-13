package server

// A feed of "something changed in document X" events. Browsers long-poll
// it, so a viewer sees an editor's save within moments of it happening.

import (
	"context"
	"sync"
	"time"
)

type change struct {
	seq int64
	doc string
}

type Changes struct {
	mu     sync.Mutex
	epoch  string
	seq    int64
	log    []change
	max    int
	notify chan struct{}
}

func NewChanges() *Changes {
	return &Changes{epoch: NewID()[:8], max: 2000, notify: make(chan struct{})}
}

func (c *Changes) Epoch() string { return c.epoch }

func (c *Changes) Seq() int64 {
	c.mu.Lock()
	defer c.mu.Unlock()
	return c.seq
}

func (c *Changes) Bump(doc string) {
	c.mu.Lock()
	c.seq++
	c.log = append(c.log, change{seq: c.seq, doc: doc})
	if len(c.log) > c.max {
		c.log = append([]change(nil), c.log[len(c.log)-c.max/2:]...)
	}
	close(c.notify)
	c.notify = make(chan struct{})
	c.mu.Unlock()
}

// Since lists documents changed after seq n. reset means the caller's view
// is too old (or from before a restart) and it should reload everything.
func (c *Changes) since(n int64, epoch string) (seq int64, docs []string, reset bool, wait chan struct{}) {
	c.mu.Lock()
	defer c.mu.Unlock()
	if epoch != c.epoch || n > c.seq || (len(c.log) > 0 && n < c.log[0].seq-1) {
		return c.seq, nil, true, nil
	}
	seen := map[string]bool{}
	for _, ch := range c.log {
		if ch.seq > n && !seen[ch.doc] {
			seen[ch.doc] = true
			docs = append(docs, ch.doc)
		}
	}
	return c.seq, docs, false, c.notify
}

// Wait returns changes after n, waiting up to timeout for one to happen.
func (c *Changes) Wait(ctx context.Context, n int64, epoch string, timeout time.Duration) (seq int64, docs []string, reset bool) {
	seq, docs, reset, wait := c.since(n, epoch)
	if reset || len(docs) > 0 || timeout <= 0 {
		return seq, docs, reset
	}
	t := time.NewTimer(timeout)
	defer t.Stop()
	select {
	case <-wait:
		seq, docs, reset, _ = c.since(n, epoch)
	case <-t.C:
	case <-ctx.Done():
	}
	return seq, docs, reset
}
