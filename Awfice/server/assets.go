package server

// Pictures are stored once, as files named by the SHA-256 of their bytes,
// so documents stay small and browsers can cache pictures forever.

import (
	"bytes"
	"crypto/sha256"
	"encoding/base64"
	"encoding/hex"
	"net/http"
	"os"
	"path/filepath"
	"regexp"
	"strings"
)

var (
	dataURLPattern = regexp.MustCompile(`data:image/(png|jpeg|jpg|gif|webp|bmp|svg\+xml);base64,([A-Za-z0-9+/]+={0,2})`)
	assetName      = regexp.MustCompile(`^[a-f0-9]{64}\.(png|jpg|gif|webp|bmp|svg)$`)
	assetExt       = map[string]string{"png": "png", "jpeg": "jpg", "jpg": "jpg", "gif": "gif", "webp": "webp", "bmp": "bmp", "svg+xml": "svg"}
	assetMime      = map[string]string{"png": "image/png", "jpg": "image/jpeg", "gif": "image/gif", "webp": "image/webp", "bmp": "image/bmp", "svg": "image/svg+xml"}
)

type Assets struct{ dir string }

func NewAssets(dir string) (*Assets, error) {
	if err := os.MkdirAll(dir, 0o755); err != nil {
		return nil, err
	}
	return &Assets{dir: dir}, nil
}

// Put stores the picture (if new) and returns its file name.
func (a *Assets) Put(data []byte, ext string) (string, error) {
	sum := sha256.Sum256(data)
	name := hex.EncodeToString(sum[:]) + "." + ext
	path := filepath.Join(a.dir, name)
	if _, err := os.Stat(path); err == nil {
		return name, nil
	}
	tmp, err := os.CreateTemp(a.dir, ".upload-*")
	if err != nil {
		return "", err
	}
	if _, err := tmp.Write(data); err != nil {
		tmp.Close()
		os.Remove(tmp.Name())
		return "", err
	}
	if err := tmp.Close(); err != nil {
		os.Remove(tmp.Name())
		return "", err
	}
	if err := os.Rename(tmp.Name(), path); err != nil {
		os.Remove(tmp.Name())
		if _, statErr := os.Stat(path); statErr == nil {
			return name, nil // another request stored the same picture first
		}
		return "", err
	}
	return name, nil
}

// Path returns the file for a valid asset name.
func (a *Assets) Path(name string) (string, string, bool) {
	m := assetName.FindStringSubmatch(name)
	if m == nil {
		return "", "", false
	}
	return filepath.Join(a.dir, name), assetMime[m[1]], true
}

// Extract moves pictures embedded in a document as data: URLs into asset
// files and points the document at them instead.
func (a *Assets) Extract(doc []byte) ([]byte, error) {
	if !bytes.Contains(doc, []byte("data:image/")) {
		return doc, nil
	}
	var firstErr error
	out := dataURLPattern.ReplaceAllFunc(doc, func(m []byte) []byte {
		parts := dataURLPattern.FindSubmatch(m)
		data, err := base64.StdEncoding.DecodeString(string(parts[2]))
		if err != nil || len(data) == 0 {
			return m
		}
		ext := assetExt[string(parts[1])]
		if ok, _ := validImage(data, ext); !ok {
			return m
		}
		name, err := a.Put(data, ext)
		if err != nil {
			if firstErr == nil {
				firstErr = err
			}
			return m
		}
		return []byte("/assets/" + name)
	})
	return out, firstErr
}

// validImage checks that bytes really are the picture type they claim, so
// nothing else (such as a web page) can be stored and served as a picture.
func validImage(data []byte, ext string) (bool, string) {
	if ext == "svg" {
		head := strings.ToLower(string(data[:min(len(data), 1024)]))
		return strings.Contains(head, "<svg"), "image/svg+xml"
	}
	sniffed := http.DetectContentType(data)
	want := assetMime[ext]
	return sniffed == want, sniffed
}
