/* AwfZip: reads ZIP archives such as .docx and .xlsx files.
   Includes its own DEFLATE decoder (RFC 1951) so Awfice needs no
   libraries and works offline. Runs in the browser and in Node. */
(function (root, factory) {
  const api = factory();
  if (typeof module === 'object' && module.exports) module.exports = api;
  else root.AwfZip = api;
})(typeof self !== 'undefined' ? self : this, function () {
  'use strict';

  class ZipError extends Error {
    constructor(message, code) { super(message); this.code = code; }
  }

  /* ================================================================ Inflate */

  const LBASE = [3, 4, 5, 6, 7, 8, 9, 10, 11, 13, 15, 17, 19, 23, 27, 31, 35, 43, 51, 59, 67, 83, 99, 115, 131, 163, 195, 227, 258];
  const LEXT = [0, 0, 0, 0, 0, 0, 0, 0, 1, 1, 1, 1, 2, 2, 2, 2, 3, 3, 3, 3, 4, 4, 4, 4, 5, 5, 5, 5, 0];
  const DBASE = [1, 2, 3, 4, 5, 7, 9, 13, 17, 25, 33, 49, 65, 97, 129, 193, 257, 385, 513, 769, 1025, 1537, 2049, 3073, 4097, 6145, 8193, 12289, 16385, 24577];
  const DEXT = [0, 0, 0, 0, 1, 1, 2, 2, 3, 3, 4, 4, 5, 5, 6, 6, 7, 7, 8, 8, 9, 9, 10, 10, 11, 11, 12, 12, 13, 13];
  const CL_ORDER = [16, 17, 18, 0, 8, 7, 9, 6, 10, 5, 11, 4, 12, 3, 13, 2, 14, 1, 15];

  /* Canonical Huffman table: count of codes per length + symbols sorted by code. */
  function huffman(lengths) {
    const count = new Uint16Array(16);
    for (let i = 0; i < lengths.length; i++) count[lengths[i]]++;
    count[0] = 0;
    const offs = new Uint16Array(16);
    for (let i = 1; i < 16; i++) offs[i] = offs[i - 1] + count[i - 1];
    const symbol = new Uint16Array(lengths.length);
    for (let s = 0; s < lengths.length; s++) if (lengths[s]) symbol[offs[lengths[s]]++] = s;
    return { count, symbol };
  }

  let FIXED_LIT = null, FIXED_DIST = null;
  function fixedTables() {
    if (!FIXED_LIT) {
      const l = new Uint8Array(288);
      for (let i = 0; i < 144; i++) l[i] = 8;
      for (let i = 144; i < 256; i++) l[i] = 9;
      for (let i = 256; i < 280; i++) l[i] = 7;
      for (let i = 280; i < 288; i++) l[i] = 8;
      FIXED_LIT = huffman(l);
      FIXED_DIST = huffman(new Uint8Array(30).fill(5));
    }
    return [FIXED_LIT, FIXED_DIST];
  }

  /* Decompresses raw DEFLATE data. `expected` (optional) sizes the output. */
  function inflate(src, expected) {
    let out = new Uint8Array(expected > 0 ? expected : Math.max(1024, src.length * 4));
    let op = 0, ip = 0, bitbuf = 0, bitcnt = 0;

    const grow = (need) => {
      if (op + need <= out.length) return;
      let size = out.length * 2;
      while (size < op + need) size *= 2;
      const next = new Uint8Array(size);
      next.set(out.subarray(0, op));
      out = next;
    };
    const bits = (n) => {
      while (bitcnt < n) {
        if (ip >= src.length) throw new ZipError('The compressed data ended early.', 'eof');
        bitbuf |= src[ip++] << bitcnt;
        bitcnt += 8;
      }
      const v = bitbuf & ((1 << n) - 1);
      bitbuf >>>= n;
      bitcnt -= n;
      return v;
    };
    const decode = (h) => {
      let code = 0, first = 0, index = 0;
      for (let len = 1; len < 16; len++) {
        code |= bits(1);
        const count = h.count[len];
        if (code - count < first) return h.symbol[index + (code - first)];
        index += count;
        first += count;
        first <<= 1;
        code <<= 1;
      }
      throw new ZipError('The compressed data is damaged.', 'huffman');
    };

    let last = 0;
    do {
      last = bits(1);
      const type = bits(2);
      if (type === 0) {
        bitbuf = 0; bitcnt = 0; // skip to the byte boundary
        if (ip + 4 > src.length) throw new ZipError('The compressed data ended early.', 'eof');
        const len = src[ip] | (src[ip + 1] << 8);
        const nlen = src[ip + 2] | (src[ip + 3] << 8);
        if ((len ^ 0xffff) !== nlen) throw new ZipError('The compressed data is damaged.', 'stored');
        ip += 4;
        if (ip + len > src.length) throw new ZipError('The compressed data ended early.', 'eof');
        grow(len);
        out.set(src.subarray(ip, ip + len), op);
        op += len;
        ip += len;
        continue;
      }
      let lit, dist;
      if (type === 1) [lit, dist] = fixedTables();
      else if (type === 2) {
        const hlit = bits(5) + 257, hdist = bits(5) + 1, hclen = bits(4) + 4;
        const clLens = new Uint8Array(19);
        for (let i = 0; i < hclen; i++) clLens[CL_ORDER[i]] = bits(3);
        const cl = huffman(clLens);
        const lens = new Uint8Array(hlit + hdist);
        for (let i = 0; i < hlit + hdist;) {
          const sym = decode(cl);
          if (sym < 16) { lens[i++] = sym; continue; }
          let rep = 0, val = 0;
          if (sym === 16) { if (!i) throw new ZipError('The compressed data is damaged.', 'repeat'); val = lens[i - 1]; rep = 3 + bits(2); }
          else if (sym === 17) rep = 3 + bits(3);
          else rep = 11 + bits(7);
          if (i + rep > hlit + hdist) throw new ZipError('The compressed data is damaged.', 'repeat');
          while (rep--) lens[i++] = val;
        }
        lit = huffman(lens.subarray(0, hlit));
        dist = huffman(lens.subarray(hlit));
      } else throw new ZipError('The compressed data is damaged.', 'blocktype');

      for (;;) {
        let sym = decode(lit);
        if (sym < 256) { grow(1); out[op++] = sym; continue; }
        if (sym === 256) break;
        sym -= 257;
        if (sym >= 29) throw new ZipError('The compressed data is damaged.', 'length');
        const len = LBASE[sym] + bits(LEXT[sym]);
        const dsym = decode(dist);
        if (dsym >= 30) throw new ZipError('The compressed data is damaged.', 'distance');
        const d = DBASE[dsym] + bits(DEXT[dsym]);
        if (d > op) throw new ZipError('The compressed data is damaged.', 'distance');
        grow(len);
        for (let k = 0; k < len; k++, op++) out[op] = out[op - d];
      }
    } while (!last);
    return op === out.length ? out : out.subarray(0, op);
  }

  /* ================================================================ ZIP */

  const utf8 = new TextDecoder('utf-8');
  const cp437 = (bytes) => { let s = ''; for (const b of bytes) s += String.fromCharCode(b); return s; };

  function u16(b, o) { return b[o] | (b[o + 1] << 8); }
  function u32(b, o) { return (b[o] | (b[o + 1] << 8) | (b[o + 2] << 16) | (b[o + 3] << 24)) >>> 0; }

  /* True for the OLE "compound file" format used by old .doc/.xls files
     and by password-protected Office files. */
  function isCompoundFile(bytes) {
    return bytes.length >= 8 && bytes[0] === 0xd0 && bytes[1] === 0xcf && bytes[2] === 0x11 && bytes[3] === 0xe0;
  }

  function read(data) {
    const bytes = data instanceof Uint8Array ? data : new Uint8Array(data);
    if (isCompoundFile(bytes)) throw new ZipError('This file uses an older or password-protected Office format.', 'cfb');
    if (bytes.length < 22 || u32(bytes, 0) !== 0x04034b50 && u32(bytes, 0) !== 0x06054b50) throw new ZipError('This isn’t a ZIP-based file.', 'notzip');

    // End of central directory: the last 22+ bytes, possibly followed by a comment.
    let eocd = -1;
    for (let i = bytes.length - 22; i >= Math.max(0, bytes.length - 22 - 65535); i--) {
      if (u32(bytes, i) === 0x06054b50) { eocd = i; break; }
    }
    if (eocd < 0) throw new ZipError('The file is damaged (no ZIP directory).', 'eocd');
    const count = u16(bytes, eocd + 10);
    let p = u32(bytes, eocd + 16);
    if (count === 0xffff || p === 0xffffffff) throw new ZipError('Files this large aren’t supported.', 'zip64');

    const entries = new Map();
    const lower = new Map();
    for (let i = 0; i < count; i++) {
      if (u32(bytes, p) !== 0x02014b50) throw new ZipError('The file is damaged (bad ZIP directory).', 'cdir');
      const flags = u16(bytes, p + 8);
      const method = u16(bytes, p + 10);
      const csize = u32(bytes, p + 20);
      const usize = u32(bytes, p + 24);
      const nlen = u16(bytes, p + 28), xlen = u16(bytes, p + 30), clen = u16(bytes, p + 32);
      const offset = u32(bytes, p + 42);
      const rawName = bytes.subarray(p + 46, p + 46 + nlen);
      const name = (flags & 0x800 ? utf8.decode(rawName) : cp437(rawName)).replace(/\\/g, '/');
      entries.set(name, { name, flags, method, csize, usize, offset });
      lower.set(name.toLowerCase(), name);
      p += 46 + nlen + xlen + clen;
    }

    const cache = new Map();
    const find = (name) => {
      const n = String(name).replace(/^\/+/, '');
      return entries.get(n) || entries.get(lower.get(n.toLowerCase()));
    };

    function getBytes(name) {
      const e = find(name);
      if (!e) return null;
      if (cache.has(e.name)) return cache.get(e.name);
      if (e.flags & 1) throw new ZipError('This file is password-protected.', 'encrypted');
      if (u32(bytes, e.offset) !== 0x04034b50) throw new ZipError('The file is damaged (bad entry).', 'local');
      const start = e.offset + 30 + u16(bytes, e.offset + 26) + u16(bytes, e.offset + 28);
      const raw = bytes.subarray(start, start + e.csize);
      let out;
      if (e.method === 0) out = raw;
      else if (e.method === 8) out = inflate(raw, e.usize);
      else throw new ZipError('This file uses a compression method Awfice can’t read.', 'method');
      cache.set(e.name, out);
      return out;
    }

    return {
      names: () => [...entries.keys()],
      has: (name) => !!find(name),
      bytes: getBytes,
      text(name) {
        const b = getBytes(name);
        if (!b) return null;
        // Strip a UTF-8 byte-order mark.
        return utf8.decode(b[0] === 0xef && b[1] === 0xbb && b[2] === 0xbf ? b.subarray(3) : b);
      },
    };
  }

  return { read, inflate, isCompoundFile, ZipError };
});
