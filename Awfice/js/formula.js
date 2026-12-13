/* Awfxel formula engine.
   Tokenizer, parser, evaluator, ~90 spreadsheet functions, value
   formatting and reference rewriting (copy/paste, insert/delete rows and
   columns, sheet renames). No DOM: it runs in the browser and in Node. */
(function (root, factory) {
  const api = factory();
  if (typeof module === 'object' && module.exports) module.exports = api;
  else root.AwfFormula = api;
})(typeof self !== 'undefined' ? self : this, function () {
  'use strict';

  /* ================================================================ Errors */

  class FErr {
    constructor(code) { this.code = code; }
    toString() { return this.code; }
  }
  const ERR = {
    DIV0: new FErr('#DIV/0!'), VALUE: new FErr('#VALUE!'), REF: new FErr('#REF!'),
    NAME: new FErr('#NAME?'), NA: new FErr('#N/A'), NUM: new FErr('#NUM!'),
    NULL: new FErr('#NULL!'), CIRC: new FErr('#CIRC!'), ERROR: new FErr('#ERROR!'),
  };
  const ERR_BY_CODE = {};
  for (const e of Object.values(ERR)) ERR_BY_CODE[e.code] = e;
  const isErr = (v) => v instanceof FErr;

  class ParseError extends Error {}

  /* ================================================================ Addresses */

  function colToIndex(letters) {
    let n = 0;
    for (const ch of letters.toUpperCase()) n = n * 26 + (ch.charCodeAt(0) - 64);
    return n - 1;
  }
  function indexToCol(i) {
    let s = '';
    let n = i + 1;
    while (n > 0) {
      const m = (n - 1) % 26;
      s = String.fromCharCode(65 + m) + s;
      n = Math.floor((n - 1) / 26);
    }
    return s;
  }
  function cellName(c, r) { return indexToCol(c) + (r + 1); }
  function parseCellName(s) {
    const m = /^\$?([A-Za-z]{1,3})\$?(\d+)$/.exec(String(s).trim());
    if (!m) return null;
    const r = parseInt(m[2], 10) - 1;
    if (r < 0) return null;
    return { c: colToIndex(m[1]), r };
  }
  function parseRangeName(s) {
    const parts = String(s).trim().split(':');
    const a = parseCellName(parts[0]);
    if (!a) return null;
    const b = parts.length > 1 ? parseCellName(parts[1]) : a;
    if (!b || parts.length > 2) return null;
    return { c1: Math.min(a.c, b.c), r1: Math.min(a.r, b.r), c2: Math.max(a.c, b.c), r2: Math.max(a.r, b.r) };
  }
  function rangeName(c1, r1, c2, r2) {
    return c1 === c2 && r1 === r2 ? cellName(c1, r1) : cellName(c1, r1) + ':' + cellName(c2, r2);
  }
  function quoteSheet(name) {
    if (/^[A-Za-z_][A-Za-z0-9_.]*$/.test(name) && !/^[A-Za-z]{1,3}\d+$/.test(name) && !/^(TRUE|FALSE)$/i.test(name)) return name;
    return "'" + name.replace(/'/g, "''") + "'";
  }

  /* ================================================================ Tokenizer */

  const REF_RE = /^(\$?)([A-Za-z]{1,3})(\$?)(\d+)/;
  const SHEET_RE = /^(?:'((?:[^']|'')+)'|([A-Za-z_][A-Za-z0-9_.]*))!/;

  function readRefAt(src, i) {
    // Returns { sheet, sheetText, ref:{c,r,absC,absR}, end } or null.
    const rest = src.slice(i);
    let sheet = null, sheetText = '', offset = 0;
    const sm = SHEET_RE.exec(rest);
    if (sm) {
      sheet = sm[1] != null ? sm[1].replace(/''/g, "'") : sm[2];
      sheetText = sm[0];
      offset = sm[0].length;
    }
    const m = REF_RE.exec(rest.slice(offset));
    if (!m) return null;
    const after = rest.charAt(offset + m[0].length);
    if (/[A-Za-z0-9_(.]/.test(after)) return null;
    const r = parseInt(m[4], 10) - 1;
    if (r < 0) return null;
    return {
      sheet, sheetText,
      ref: { c: colToIndex(m[2]), r, absC: m[1] === '$', absR: m[3] === '$' },
      end: i + offset + m[0].length,
    };
  }

  function tokenize(src) {
    const toks = [];
    let i = 0;
    const n = src.length;
    while (i < n) {
      const ch = src[i];
      if (/\s/.test(ch)) { i++; continue; }
      const start = i;

      if (ch === '"') {
        let j = i + 1, s = '';
        for (;;) {
          if (j >= n) throw new ParseError('Missing closing quote');
          if (src[j] === '"') {
            if (src[j + 1] === '"') { s += '"'; j += 2; continue; }
            break;
          }
          s += src[j++];
        }
        toks.push({ t: 'str', v: s, s: start, e: j + 1 });
        i = j + 1;
        continue;
      }

      const num = /^(\d+\.?\d*|\.\d+)(e[+-]?\d+)?/i.exec(src.slice(i));
      if (num && !/^[A-Za-z]/.test(src.slice(i + num[0].length))) {
        toks.push({ t: 'num', v: parseFloat(num[0]), s: start, e: i + num[0].length });
        i += num[0].length;
        continue;
      }

      if (ch === '#') {
        const em = /^#(DIV\/0!|VALUE!|REF!|NAME\?|N\/A|NUM!|NULL!|CIRC!|ERROR!)/i.exec(src.slice(i));
        if (!em) throw new ParseError('Unknown error literal');
        toks.push({ t: 'err', v: ERR_BY_CODE[em[0].toUpperCase()], s: start, e: i + em[0].length });
        i += em[0].length;
        continue;
      }

      if (ch === "'" || /[A-Za-z_$]/.test(ch)) {
        const a = readRefAt(src, i);
        if (a) {
          // Range?  A1:B2 or Sheet!A1:B2
          let j = a.end;
          while (src[j] === ' ') j++;
          if (src[j] === ':') {
            let k = j + 1;
            while (src[k] === ' ') k++;
            const b = readRefAt(src, k);
            if (b && !b.sheet) {
              toks.push({ t: 'range', sheet: a.sheet, sheetText: a.sheetText, a: a.ref, b: b.ref, s: start, e: b.end });
              i = b.end;
              continue;
            }
          }
          toks.push({ t: 'ref', sheet: a.sheet, sheetText: a.sheetText, ref: a.ref, s: start, e: a.end });
          i = a.end;
          continue;
        }
        if (ch === "'") throw new ParseError('Unexpected quote');
        const id = /^[A-Za-z_][A-Za-z0-9_.]*/.exec(src.slice(i));
        if (id) {
          let j = i + id[0].length;
          while (src[j] === ' ') j++;
          const name = id[0].toUpperCase();
          if (src[j] === '(') toks.push({ t: 'func', v: name, s: start, e: i + id[0].length });
          else if (name === 'TRUE' || name === 'FALSE') toks.push({ t: 'bool', v: name === 'TRUE', s: start, e: i + id[0].length });
          else toks.push({ t: 'name', v: name, s: start, e: i + id[0].length });
          i += id[0].length;
          continue;
        }
        throw new ParseError('Unexpected character ' + ch);
      }

      const two = src.substr(i, 2);
      if (two === '<=' || two === '>=' || two === '<>') {
        toks.push({ t: 'op', v: two, s: start, e: i + 2 });
        i += 2;
        continue;
      }
      if ('+-*/^&=<>%'.includes(ch)) { toks.push({ t: 'op', v: ch, s: start, e: i + 1 }); i++; continue; }
      if (ch === '(') { toks.push({ t: 'lp', s: start, e: i + 1 }); i++; continue; }
      if (ch === ')') { toks.push({ t: 'rp', s: start, e: i + 1 }); i++; continue; }
      if (ch === ',' || ch === ';') { toks.push({ t: 'comma', s: start, e: i + 1 }); i++; continue; }
      throw new ParseError('Unexpected character ' + ch);
    }
    return toks;
  }

  /* ================================================================ Parser */

  function parse(src) {
    const toks = tokenize(src);
    let p = 0;
    const peek = () => toks[p];
    const isOp = (...ops) => peek() && peek().t === 'op' && ops.includes(peek().v);

    function expression() { return comparison(); }
    function comparison() {
      let a = concat();
      while (isOp('=', '<>', '<', '>', '<=', '>=')) { const op = toks[p++].v; a = { type: 'bin', op, a, b: concat() }; }
      return a;
    }
    function concat() {
      let a = additive();
      while (isOp('&')) { p++; a = { type: 'bin', op: '&', a, b: additive() }; }
      return a;
    }
    function additive() {
      let a = multiplicative();
      while (isOp('+', '-')) { const op = toks[p++].v; a = { type: 'bin', op, a, b: multiplicative() }; }
      return a;
    }
    function multiplicative() {
      let a = power();
      while (isOp('*', '/')) { const op = toks[p++].v; a = { type: 'bin', op, a, b: power() }; }
      return a;
    }
    function power() {
      let a = unary();
      while (isOp('^')) { p++; a = { type: 'bin', op: '^', a, b: unary() }; }
      return a;
    }
    function unary() {
      if (isOp('-', '+')) { const op = toks[p++].v; return { type: 'un', op, a: unary() }; }
      return postfix();
    }
    function postfix() {
      let a = primary();
      while (isOp('%')) { p++; a = { type: 'pct', a }; }
      return a;
    }
    function primary() {
      const t = toks[p++];
      if (!t) throw new ParseError('Formula ends too early');
      switch (t.t) {
        case 'num': return { type: 'num', v: t.v };
        case 'str': return { type: 'str', v: t.v };
        case 'bool': return { type: 'bool', v: t.v };
        case 'err': return { type: 'err', v: t.v };
        case 'ref': return { type: 'ref', sheet: t.sheet, c: t.ref.c, r: t.ref.r };
        case 'range': return {
          type: 'range', sheet: t.sheet,
          c1: Math.min(t.a.c, t.b.c), r1: Math.min(t.a.r, t.b.r),
          c2: Math.max(t.a.c, t.b.c), r2: Math.max(t.a.r, t.b.r),
        };
        case 'name': return { type: 'name', name: t.v };
        case 'lp': {
          const e = expression();
          if (!peek() || peek().t !== 'rp') throw new ParseError('Missing )');
          p++;
          return e;
        }
        case 'func': {
          p++; // (
          const args = [];
          if (peek() && peek().t === 'rp') { p++; return { type: 'func', name: t.v, args }; }
          for (;;) {
            if (peek() && (peek().t === 'comma' || peek().t === 'rp')) args.push({ type: 'missing' });
            else args.push(expression());
            const nx = toks[p++];
            if (!nx) throw new ParseError('Missing )');
            if (nx.t === 'rp') break;
            if (nx.t !== 'comma') throw new ParseError('Expected , or )');
          }
          return { type: 'func', name: t.v, args };
        }
        default: throw new ParseError('Unexpected ' + (t.v || t.t));
      }
    }

    const ast = expression();
    if (p < toks.length) throw new ParseError('Unexpected ' + (toks[p].v || toks[p].t));
    return ast;
  }

  /* ================================================================ Values */

  class Range {
    constructor(rows) { this.rows = rows; }
    get height() { return this.rows.length; }
    get width() { return this.rows.length ? this.rows[0].length : 0; }
    flat() { const out = []; for (const row of this.rows) for (const v of row) out.push(v); return out; }
  }

  function fmtNumberGeneral(n) {
    if (!isFinite(n)) return '#NUM!';
    if (Number.isInteger(n) && Math.abs(n) < 1e15) return String(n);
    const abs = Math.abs(n);
    if (abs !== 0 && (abs >= 1e15 || abs < 1e-9)) return n.toExponential(5).replace(/\.?0+e/, 'e');
    return String(parseFloat(n.toPrecision(15)));
  }

  function toNum(v) {
    if (v == null) return 0;
    if (typeof v === 'number') return v;
    if (typeof v === 'boolean') return v ? 1 : 0;
    if (isErr(v)) return v;
    if (v instanceof Range) return ERR.VALUE;
    const s = String(v).trim();
    if (s === '') return ERR.VALUE;
    const n = parseNumberText(s);
    return n == null ? ERR.VALUE : n;
  }
  function toStr(v) {
    if (v == null) return '';
    if (typeof v === 'number') return fmtNumberGeneral(v);
    if (typeof v === 'boolean') return v ? 'TRUE' : 'FALSE';
    if (isErr(v)) return v;
    if (v instanceof Range) return ERR.VALUE;
    return String(v);
  }
  function toBool(v) {
    if (v == null) return false;
    if (typeof v === 'boolean') return v;
    if (typeof v === 'number') return v !== 0;
    if (isErr(v)) return v;
    if (v instanceof Range) return ERR.VALUE;
    const s = String(v).trim().toUpperCase();
    if (s === 'TRUE') return true;
    if (s === 'FALSE') return false;
    return ERR.VALUE;
  }

  /* Parses typed text like "1,234.5", "$12", "45%" or "-3e2". */
  function parseNumberText(s) {
    let t = String(s).trim();
    if (!t) return null;
    let pct = false, neg = false;
    if (/^\(.*\)$/.test(t)) { neg = true; t = t.slice(1, -1).trim(); }
    if (t.endsWith('%')) { pct = true; t = t.slice(0, -1).trim(); }
    if (/^[-+]?[$€£¥]/.test(t)) t = t.replace(/[$€£¥]/, '');
    if (/^[-+]?(\d{1,3}(,\d{3})+)(\.\d*)?$/.test(t)) t = t.replace(/,/g, '');
    if (!/^[-+]?(\d+\.?\d*|\.\d+)(e[-+]?\d+)?$/i.test(t)) return null;
    let n = parseFloat(t);
    if (pct) n /= 100;
    if (neg) n = -n;
    return n;
  }

  function typeRank(v) {
    if (typeof v === 'number') return 0;
    if (typeof v === 'string') return 1;
    if (typeof v === 'boolean') return 2;
    return 3;
  }
  function compare(a, b) {
    if (a == null) a = typeof b === 'string' ? '' : typeof b === 'boolean' ? false : 0;
    if (b == null) b = typeof a === 'string' ? '' : typeof a === 'boolean' ? false : 0;
    const ra = typeRank(a), rb = typeRank(b);
    if (ra !== rb) return ra < rb ? -1 : 1;
    if (typeof a === 'string') {
      const x = a.toLowerCase(), y = b.toLowerCase();
      return x < y ? -1 : x > y ? 1 : 0;
    }
    if (typeof a === 'boolean') return a === b ? 0 : a ? 1 : -1;
    return a < b ? -1 : a > b ? 1 : 0;
  }

  /* Serial dates (day 0 = 1899-12-30, as in common spreadsheets). */
  const EPOCH = Date.UTC(1899, 11, 30);
  const DAY = 86400000;
  function dateToSerial(y, m, d) { return (Date.UTC(y, m - 1, d) - EPOCH) / DAY; }
  function serialToDate(n) { return new Date(EPOCH + Math.round(n * DAY)); }
  function nowSerial() {
    const d = new Date();
    return (Date.UTC(d.getFullYear(), d.getMonth(), d.getDate(), d.getHours(), d.getMinutes(), d.getSeconds()) - EPOCH) / DAY;
  }

  /* ================================================================ Criteria (COUNTIF etc.) */

  function makeCriteria(crit) {
    if (typeof crit === 'number' || typeof crit === 'boolean') return (v) => v === crit || (typeof v === 'string' && parseNumberText(v) === crit);
    if (crit == null) return (v) => v == null || v === '';
    const s = String(crit);
    const m = /^(<=|>=|<>|<|>|=)?(.*)$/s.exec(s);
    const op = m[1] || '=';
    const rhsText = m[2];
    const rhsNum = parseNumberText(rhsText);
    const rhsBool = /^(true|false)$/i.test(rhsText) ? rhsText.toLowerCase() === 'true' : null;
    if (rhsText === '' && (op === '=' || op === '<>')) {
      return op === '=' ? (v) => v == null || v === '' : (v) => !(v == null || v === '');
    }
    if (rhsNum != null) {
      return (v) => {
        const n = typeof v === 'number' ? v : null;
        if (n == null) return op === '<>';
        switch (op) {
          case '=': return n === rhsNum;
          case '<>': return n !== rhsNum;
          case '<': return n < rhsNum;
          case '>': return n > rhsNum;
          case '<=': return n <= rhsNum;
          case '>=': return n >= rhsNum;
        }
        return false;
      };
    }
    if (rhsBool != null && (op === '=' || op === '<>')) {
      return (v) => (op === '=') === (v === rhsBool);
    }
    if (op === '=' || op === '<>') {
      const re = new RegExp('^' + rhsText.replace(/[.+^${}()|[\]\\]/g, '\\$&').replace(/~\*/g, '\u0001').replace(/~\?/g, '\u0002').replace(/\*/g, '.*').replace(/\?/g, '.').replace(/\u0001/g, '\\*').replace(/\u0002/g, '\\?') + '$', 'is');
      return (v) => {
        const hit = typeof v === 'string' && re.test(v);
        return op === '=' ? hit : !hit;
      };
    }
    return (v) => {
      if (typeof v !== 'string') return false;
      const c = compare(v, rhsText);
      switch (op) {
        case '<': return c < 0;
        case '>': return c > 0;
        case '<=': return c <= 0;
        case '>=': return c >= 0;
      }
      return false;
    };
  }

  /* ================================================================ Functions */

  // Collects numbers the way SUM does: numbers inside ranges, coerced
  // scalars typed directly as arguments, errors propagate.
  function collectNumbers(args, opts) {
    const o = opts || {};
    const out = [];
    for (const a of args) {
      if (a instanceof Range) {
        for (const v of a.flat()) {
          if (isErr(v)) return v;
          if (typeof v === 'number') out.push(v);
          else if (o.countText && (typeof v === 'string' || typeof v === 'boolean')) out.push(typeof v === 'boolean' ? (v ? 1 : 0) : 0);
        }
      } else if (a === MISSING) {
        continue;
      } else {
        if (isErr(a)) return a;
        if (a == null) { out.push(0); continue; }
        const n = toNum(a);
        if (isErr(n)) return n;
        out.push(n);
      }
    }
    return out;
  }
  const MISSING = { missing: true };

  function flatValues(args) {
    const out = [];
    for (const a of args) {
      if (a instanceof Range) out.push(...a.flat());
      else if (a !== MISSING) out.push(a);
    }
    return out;
  }

  function num(v) { const n = toNum(v); if (isErr(n)) throw n; return n; }
  function str(v) { const s = toStr(v); if (isErr(s)) throw s; return s; }
  function bool(v) { const b = toBool(v); if (isErr(b)) throw b; return b; }
  function arg(args, i, def) { return i < args.length && args[i] !== MISSING ? args[i] : def; }
  function asRange(v) {
    if (v instanceof Range) return v;
    if (isErr(v)) throw v;
    return new Range([[v]]);
  }
  function nums(args, opts) { const r = collectNumbers(args, opts); if (isErr(r)) throw r; return r; }

  function roundTo(n, digits, mode) {
    const f = Math.pow(10, digits);
    const x = n * f;
    let y;
    const eps = 1e-9 * Math.max(1, Math.abs(x));
    if (mode === 'up') y = x >= 0 ? Math.ceil(x - eps) : Math.floor(x + eps);
    else if (mode === 'down') y = x >= 0 ? Math.floor(x + eps) : Math.ceil(x - eps);
    else y = Math.sign(x) * Math.round(Math.abs(x) + eps);
    return y / f;
  }

  function lookupIndex(key, values, mode) {
    // mode 0: exact, 1: largest <= key (sorted asc), -1: smallest >= key (sorted desc)
    if (mode === 0) {
      if (typeof key === 'string' && /[*?]/.test(key)) {
        const test = makeCriteria(key);
        return values.findIndex((v) => test(v));
      }
      return values.findIndex((v) => v != null && compare(v, key) === 0 && typeRank(v) === typeRank(key));
    }
    let best = -1;
    for (let i = 0; i < values.length; i++) {
      const v = values[i];
      if (v == null || typeRank(v) !== typeRank(key)) continue;
      const c = compare(v, key);
      if (mode === 1) { if (c <= 0) best = i; else break; }
      else { if (c >= 0) best = i; else break; }
    }
    return best;
  }

  function textFormat(n, fmt) {
    const f = String(fmt);
    if (/^@$/.test(f)) return toStr(n);
    if (/[dmy]/i.test(f) && !/[#0]/.test(f)) {
      const d = serialToDate(n);
      const pad = (x) => String(x).padStart(2, '0');
      const MONTHS = ['January', 'February', 'March', 'April', 'May', 'June', 'July', 'August', 'September', 'October', 'November', 'December'];
      const DAYS = ['Sunday', 'Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday'];
      return f.replace(/yyyy|yy|mmmm|mmm|mm|m|dddd|ddd|dd|d/gi, (tok) => {
        switch (tok.toLowerCase()) {
          case 'yyyy': return String(d.getUTCFullYear());
          case 'yy': return pad(d.getUTCFullYear() % 100);
          case 'mmmm': return MONTHS[d.getUTCMonth()];
          case 'mmm': return MONTHS[d.getUTCMonth()].slice(0, 3);
          case 'mm': return pad(d.getUTCMonth() + 1);
          case 'm': return String(d.getUTCMonth() + 1);
          case 'dddd': return DAYS[d.getUTCDay()];
          case 'ddd': return DAYS[d.getUTCDay()].slice(0, 3);
          case 'dd': return pad(d.getUTCDate());
          case 'd': return String(d.getUTCDate());
        }
        return tok;
      });
    }
    const m = /^([^#0]*)([#0,]*)(\.([0#]+))?(%?)(.*)$/.exec(f);
    if (!m) return toStr(n);
    const [, prefix, intPart, , decPart, pct, suffix] = m;
    let v = pct ? n * 100 : n;
    const decimals = decPart ? decPart.length : 0;
    const grouping = intPart.includes(',');
    const s = Math.abs(v).toLocaleString('en-US', { minimumFractionDigits: decimals, maximumFractionDigits: decimals, useGrouping: grouping });
    return (v < 0 ? '-' : '') + prefix + s + pct + suffix;
  }

  const FN = {
    // ---- Math & aggregates
    SUM: (a) => nums(a).reduce((x, y) => x + y, 0),
    PRODUCT: (a) => nums(a).reduce((x, y) => x * y, 1),
    AVERAGE: (a) => { const n = nums(a); if (!n.length) throw ERR.DIV0; return n.reduce((x, y) => x + y, 0) / n.length; },
    AVERAGEA: (a) => { const n = nums(a, { countText: true }); if (!n.length) throw ERR.DIV0; return n.reduce((x, y) => x + y, 0) / n.length; },
    MIN: (a) => { const n = nums(a); return n.length ? Math.min(...n) : 0; },
    MAX: (a) => { const n = nums(a); return n.length ? Math.max(...n) : 0; },
    COUNT: (a) => {
      let c = 0;
      for (const x of a) {
        if (x instanceof Range) { for (const v of x.flat()) if (typeof v === 'number') c++; }
        else if (x !== MISSING && (typeof x === 'number' || (typeof x === 'string' && parseNumberText(x) != null) || typeof x === 'boolean')) c++;
      }
      return c;
    },
    COUNTA: (a) => flatValues(a).filter((v) => v != null && v !== '').length,
    COUNTBLANK: (a) => flatValues(a).filter((v) => v == null || v === '').length,
    MEDIAN: (a) => {
      const n = nums(a).sort((x, y) => x - y);
      if (!n.length) throw ERR.NUM;
      const mid = Math.floor(n.length / 2);
      return n.length % 2 ? n[mid] : (n[mid - 1] + n[mid]) / 2;
    },
    MODE: (a) => {
      const n = nums(a); const counts = new Map(); let best = null, bestC = 1;
      for (const x of n) { const c = (counts.get(x) || 0) + 1; counts.set(x, c); if (c > bestC) { bestC = c; best = x; } }
      if (best == null) throw ERR.NA;
      return best;
    },
    STDEV: (a) => { const n = nums(a); if (n.length < 2) throw ERR.DIV0; const m = n.reduce((x, y) => x + y, 0) / n.length; return Math.sqrt(n.reduce((s, x) => s + (x - m) ** 2, 0) / (n.length - 1)); },
    STDEVP: (a) => { const n = nums(a); if (!n.length) throw ERR.DIV0; const m = n.reduce((x, y) => x + y, 0) / n.length; return Math.sqrt(n.reduce((s, x) => s + (x - m) ** 2, 0) / n.length); },
    VAR: (a) => { const n = nums(a); if (n.length < 2) throw ERR.DIV0; const m = n.reduce((x, y) => x + y, 0) / n.length; return n.reduce((s, x) => s + (x - m) ** 2, 0) / (n.length - 1); },
    VARP: (a) => { const n = nums(a); if (!n.length) throw ERR.DIV0; const m = n.reduce((x, y) => x + y, 0) / n.length; return n.reduce((s, x) => s + (x - m) ** 2, 0) / n.length; },
    LARGE: (a) => { const n = nums([a[0]]).sort((x, y) => y - x); const k = num(a[1]); if (k < 1 || k > n.length) throw ERR.NUM; return n[Math.ceil(k) - 1]; },
    SMALL: (a) => { const n = nums([a[0]]).sort((x, y) => x - y); const k = num(a[1]); if (k < 1 || k > n.length) throw ERR.NUM; return n[Math.ceil(k) - 1]; },
    RANK: (a) => {
      const x = num(a[0]); const n = nums([a[1]]); const asc = arg(a, 2, 0) ? num(a[2]) !== 0 : false;
      if (!n.includes(x)) throw ERR.NA;
      return 1 + n.filter((v) => (asc ? v < x : v > x)).length;
    },
    SUMPRODUCT: (a) => {
      const ranges = a.filter((x) => x !== MISSING).map(asRange);
      const len = ranges[0].flat().length;
      if (ranges.some((r) => r.flat().length !== len)) throw ERR.VALUE;
      const flats = ranges.map((r) => r.flat());
      let total = 0;
      for (let i = 0; i < len; i++) total += flats.reduce((p, f) => p * (typeof f[i] === 'number' ? f[i] : 0), 1);
      return total;
    },
    ABS: (a) => Math.abs(num(a[0])),
    SQRT: (a) => { const n = num(a[0]); if (n < 0) throw ERR.NUM; return Math.sqrt(n); },
    POWER: (a) => Math.pow(num(a[0]), num(a[1])),
    EXP: (a) => Math.exp(num(a[0])),
    LN: (a) => { const n = num(a[0]); if (n <= 0) throw ERR.NUM; return Math.log(n); },
    LOG: (a) => { const n = num(a[0]); const b = num(arg(a, 1, 10)); if (n <= 0 || b <= 0 || b === 1) throw ERR.NUM; return Math.log(n) / Math.log(b); },
    LOG10: (a) => { const n = num(a[0]); if (n <= 0) throw ERR.NUM; return Math.log10(n); },
    PI: () => Math.PI,
    SIN: (a) => Math.sin(num(a[0])), COS: (a) => Math.cos(num(a[0])), TAN: (a) => Math.tan(num(a[0])),
    RADIANS: (a) => num(a[0]) * Math.PI / 180, DEGREES: (a) => num(a[0]) * 180 / Math.PI,
    ROUND: (a) => roundTo(num(a[0]), num(arg(a, 1, 0)), 'half'),
    ROUNDUP: (a) => roundTo(num(a[0]), num(arg(a, 1, 0)), 'up'),
    ROUNDDOWN: (a) => roundTo(num(a[0]), num(arg(a, 1, 0)), 'down'),
    TRUNC: (a) => roundTo(num(a[0]), num(arg(a, 1, 0)), 'down'),
    INT: (a) => Math.floor(num(a[0])),
    MOD: (a) => { const x = num(a[0]), d = num(a[1]); if (d === 0) throw ERR.DIV0; return x - d * Math.floor(x / d); },
    SIGN: (a) => Math.sign(num(a[0])),
    CEILING: (a) => { const x = num(a[0]), s = num(arg(a, 1, 1)); if (s === 0) return 0; return Math.ceil(x / s - 1e-12) * s; },
    FLOOR: (a) => { const x = num(a[0]), s = num(arg(a, 1, 1)); if (s === 0) throw ERR.DIV0; return Math.floor(x / s + 1e-12) * s; },
    RAND: () => Math.random(),
    RANDBETWEEN: (a) => { const lo = Math.ceil(num(a[0])), hi = Math.floor(num(a[1])); if (lo > hi) throw ERR.NUM; return lo + Math.floor(Math.random() * (hi - lo + 1)); },
    // ---- Logic
    AND: (a) => { const v = flatValues(a).filter((x) => x != null && typeof x !== 'string'); if (!v.length) throw ERR.VALUE; return v.every((x) => bool(x)); },
    OR: (a) => { const v = flatValues(a).filter((x) => x != null && typeof x !== 'string'); if (!v.length) throw ERR.VALUE; return v.some((x) => bool(x)); },
    XOR: (a) => flatValues(a).filter((x) => x != null && typeof x !== 'string').reduce((acc, x) => acc !== bool(x), false),
    NOT: (a) => !bool(a[0]),
    TRUE: () => true,
    FALSE: () => false,
    ISBLANK: (a) => a[0] == null,
    ISNUMBER: (a) => typeof a[0] === 'number',
    ISTEXT: (a) => typeof a[0] === 'string',
    ISLOGICAL: (a) => typeof a[0] === 'boolean',
    ISERROR: (a) => isErr(a[0]),
    ISNA: (a) => a[0] === ERR.NA,
    ISEVEN: (a) => Math.floor(Math.abs(num(a[0]))) % 2 === 0,
    ISODD: (a) => Math.floor(Math.abs(num(a[0]))) % 2 === 1,
    NA: () => { throw ERR.NA; },
    CHOOSE: (a) => { const i = Math.floor(num(a[0])); if (i < 1 || i >= a.length) throw ERR.VALUE; return a[i] === MISSING ? 0 : a[i]; },
    // ---- Text
    CONCAT: (a) => flatValues(a).map((v) => str(v)).join(''),
    CONCATENATE: (a) => a.map((v) => str(v === MISSING ? '' : v)).join(''),
    TEXTJOIN: (a) => {
      const delim = str(a[0]); const skip = bool(a[1]);
      return flatValues(a.slice(2)).map((v) => str(v)).filter((s) => !(skip && s === '')).join(delim);
    },
    LEN: (a) => str(a[0]).length,
    UPPER: (a) => str(a[0]).toUpperCase(),
    LOWER: (a) => str(a[0]).toLowerCase(),
    PROPER: (a) => str(a[0]).toLowerCase().replace(/(^|[^a-z\u00c0-\u024f])([a-z\u00c0-\u024f])/g, (m, p, c) => p + c.toUpperCase()),
    TRIM: (a) => str(a[0]).trim().replace(/ {2,}/g, ' '),
    LEFT: (a) => { const n = num(arg(a, 1, 1)); if (n < 0) throw ERR.VALUE; return str(a[0]).slice(0, n); },
    RIGHT: (a) => { const n = num(arg(a, 1, 1)); if (n < 0) throw ERR.VALUE; const s = str(a[0]); return n === 0 ? '' : s.slice(-n); },
    MID: (a) => { const s = str(a[0]); const st = num(a[1]), n = num(a[2]); if (st < 1 || n < 0) throw ERR.VALUE; return s.substr(st - 1, n); },
    FIND: (a) => { const f = str(a[0]), s = str(a[1]); const st = num(arg(a, 2, 1)); const i = s.indexOf(f, st - 1); if (i < 0) throw ERR.VALUE; return i + 1; },
    SEARCH: (a) => { const f = str(a[0]).toLowerCase(), s = str(a[1]).toLowerCase(); const st = num(arg(a, 2, 1)); const i = s.indexOf(f, st - 1); if (i < 0) throw ERR.VALUE; return i + 1; },
    SUBSTITUTE: (a) => {
      const s = str(a[0]), o = str(a[1]), n = str(a[2]);
      if (!o) return s;
      if (arg(a, 3, null) == null) return s.split(o).join(n);
      const which = num(a[3]); let idx = -1;
      for (let k = 0; k < which; k++) { idx = s.indexOf(o, idx + 1); if (idx < 0) return s; }
      return s.slice(0, idx) + n + s.slice(idx + o.length);
    },
    REPLACE: (a) => { const s = str(a[0]); const st = num(a[1]), n = num(a[2]); return s.slice(0, st - 1) + str(a[3]) + s.slice(st - 1 + n); },
    REPT: (a) => { const n = num(a[1]); if (n < 0) throw ERR.VALUE; return str(a[0]).repeat(Math.floor(n)); },
    EXACT: (a) => str(a[0]) === str(a[1]),
    VALUE: (a) => { if (typeof a[0] === 'number') return a[0]; const n = parseNumberText(str(a[0])); if (n == null) throw ERR.VALUE; return n; },
    TEXT: (a) => textFormat(num(a[0]), str(a[1])),
    CHAR: (a) => String.fromCharCode(num(a[0])),
    CODE: (a) => { const s = str(a[0]); if (!s) throw ERR.VALUE; return s.charCodeAt(0); },
    T: (a) => (typeof a[0] === 'string' ? a[0] : ''),
    N: (a) => (typeof a[0] === 'number' ? a[0] : typeof a[0] === 'boolean' ? (a[0] ? 1 : 0) : 0),
    // ---- Dates
    TODAY: () => { const d = new Date(); return dateToSerial(d.getFullYear(), d.getMonth() + 1, d.getDate()); },
    NOW: () => nowSerial(),
    DATE: (a) => dateToSerial(num(a[0]), num(a[1]), num(a[2])),
    YEAR: (a) => serialToDate(num(a[0])).getUTCFullYear(),
    MONTH: (a) => serialToDate(num(a[0])).getUTCMonth() + 1,
    DAY: (a) => serialToDate(num(a[0])).getUTCDate(),
    WEEKDAY: (a) => {
      const d = serialToDate(num(a[0])).getUTCDay();
      const type = num(arg(a, 1, 1));
      if (type === 2) return d === 0 ? 7 : d;
      if (type === 3) return d === 0 ? 6 : d - 1;
      return d + 1;
    },
    DAYS: (a) => Math.floor(num(a[0])) - Math.floor(num(a[1])),
    EDATE: (a) => { const d = serialToDate(num(a[0])); return dateToSerial(d.getUTCFullYear(), d.getUTCMonth() + 1 + num(a[1]), d.getUTCDate()); },
    // ---- Conditional aggregates
    SUMIF: (a) => {
      const crit = makeCriteria(a[1]);
      const test = asRange(a[0]);
      const sum = arg(a, 2, null) ? asRange(a[2]) : test;
      let total = 0;
      test.rows.forEach((row, i) => row.forEach((v, j) => {
        if (crit(v)) { const s = sum.rows[i] && sum.rows[i][j]; if (typeof s === 'number') total += s; }
      }));
      return total;
    },
    COUNTIF: (a) => { const crit = makeCriteria(a[1]); return asRange(a[0]).flat().filter((v) => crit(v)).length; },
    AVERAGEIF: (a) => {
      const crit = makeCriteria(a[1]);
      const test = asRange(a[0]);
      const avg = arg(a, 2, null) ? asRange(a[2]) : test;
      let total = 0, count = 0;
      test.rows.forEach((row, i) => row.forEach((v, j) => {
        if (crit(v)) { const s = avg.rows[i] && avg.rows[i][j]; if (typeof s === 'number') { total += s; count++; } }
      }));
      if (!count) throw ERR.DIV0;
      return total / count;
    },
    SUMIFS: (a) => {
      const sum = asRange(a[0]).flat();
      const tests = [];
      for (let i = 1; i + 1 < a.length; i += 2) tests.push([asRange(a[i]).flat(), makeCriteria(a[i + 1])]);
      if (tests.some(([r]) => r.length !== sum.length)) throw ERR.VALUE;
      let total = 0;
      sum.forEach((s, k) => { if (typeof s === 'number' && tests.every(([r, c]) => c(r[k]))) total += s; });
      return total;
    },
    COUNTIFS: (a) => {
      const tests = [];
      for (let i = 0; i + 1 < a.length; i += 2) tests.push([asRange(a[i]).flat(), makeCriteria(a[i + 1])]);
      const len = tests[0][0].length;
      if (tests.some(([r]) => r.length !== len)) throw ERR.VALUE;
      let c = 0;
      for (let k = 0; k < len; k++) if (tests.every(([r, t]) => t(r[k]))) c++;
      return c;
    },
    AVERAGEIFS: (a) => {
      const vals = asRange(a[0]).flat();
      const tests = [];
      for (let i = 1; i + 1 < a.length; i += 2) tests.push([asRange(a[i]).flat(), makeCriteria(a[i + 1])]);
      let total = 0, count = 0;
      vals.forEach((s, k) => { if (typeof s === 'number' && tests.every(([r, c]) => c(r[k]))) { total += s; count++; } });
      if (!count) throw ERR.DIV0;
      return total / count;
    },
    MAXIFS: (a) => {
      const vals = asRange(a[0]).flat(); const tests = [];
      for (let i = 1; i + 1 < a.length; i += 2) tests.push([asRange(a[i]).flat(), makeCriteria(a[i + 1])]);
      const hit = vals.filter((s, k) => typeof s === 'number' && tests.every(([r, c]) => c(r[k])));
      return hit.length ? Math.max(...hit) : 0;
    },
    MINIFS: (a) => {
      const vals = asRange(a[0]).flat(); const tests = [];
      for (let i = 1; i + 1 < a.length; i += 2) tests.push([asRange(a[i]).flat(), makeCriteria(a[i + 1])]);
      const hit = vals.filter((s, k) => typeof s === 'number' && tests.every(([r, c]) => c(r[k])));
      return hit.length ? Math.min(...hit) : 0;
    },
    // ---- Lookup
    VLOOKUP: (a) => {
      const key = a[0]; const table = asRange(a[1]); const col = Math.floor(num(a[2]));
      const approx = arg(a, 3, true) === MISSING ? true : bool(arg(a, 3, true));
      if (col < 1 || col > table.width) throw ERR.REF;
      const i = lookupIndex(key, table.rows.map((r) => r[0]), approx ? 1 : 0);
      if (i < 0) throw ERR.NA;
      return table.rows[i][col - 1];
    },
    HLOOKUP: (a) => {
      const key = a[0]; const table = asRange(a[1]); const row = Math.floor(num(a[2]));
      const approx = bool(arg(a, 3, true));
      if (row < 1 || row > table.height) throw ERR.REF;
      const i = lookupIndex(key, table.rows[0], approx ? 1 : 0);
      if (i < 0) throw ERR.NA;
      return table.rows[row - 1][i];
    },
    XLOOKUP: (a) => {
      const key = a[0]; const look = asRange(a[1]).flat(); const ret = asRange(a[2]);
      const i = lookupIndex(key, look, 0);
      if (i < 0) { if (arg(a, 3, MISSING) !== MISSING) return a[3]; throw ERR.NA; }
      const flat = ret.flat();
      if (ret.height === 1 || ret.width === 1) return flat[i];
      throw ERR.VALUE;
    },
    INDEX: (a) => {
      const r = asRange(a[0]);
      let row = Math.floor(num(arg(a, 1, 1)));
      let col = Math.floor(num(arg(a, 2, 1)));
      if (r.height === 1 && arg(a, 2, null) == null) { col = row; row = 1; }
      if (row < 1 || col < 1 || row > r.height || col > r.width) throw ERR.REF;
      return r.rows[row - 1][col - 1];
    },
    MATCH: (a) => {
      const key = a[0]; const vals = asRange(a[1]).flat();
      const type = Math.sign(num(arg(a, 2, 1)));
      const i = lookupIndex(key, vals, type);
      if (i < 0) throw ERR.NA;
      return i + 1;
    },
    ROWS: (a) => asRange(a[0]).height,
    COLUMNS: (a) => asRange(a[0]).width,
    // ---- Finance
    PMT: (a) => {
      const rate = num(a[0]), n = num(a[1]), pv = num(a[2]), fv = num(arg(a, 3, 0)), type = num(arg(a, 4, 0));
      if (n === 0) throw ERR.NUM;
      if (rate === 0) return -(pv + fv) / n;
      const f = Math.pow(1 + rate, n);
      return -(rate * (pv * f + fv)) / ((1 + rate * type) * (f - 1));
    },
    FV: (a) => {
      const rate = num(a[0]), n = num(a[1]), pmt = num(a[2]), pv = num(arg(a, 3, 0)), type = num(arg(a, 4, 0));
      if (rate === 0) return -(pv + pmt * n);
      const f = Math.pow(1 + rate, n);
      return -(pv * f + pmt * (1 + rate * type) * (f - 1) / rate);
    },
    PV: (a) => {
      const rate = num(a[0]), n = num(a[1]), pmt = num(a[2]), fv = num(arg(a, 3, 0)), type = num(arg(a, 4, 0));
      if (rate === 0) return -(fv + pmt * n);
      const f = Math.pow(1 + rate, n);
      return -(fv + pmt * (1 + rate * type) * (f - 1) / rate) / f;
    },
    NPV: (a) => { const rate = num(a[0]); return nums(a.slice(1)).reduce((s, v, i) => s + v / Math.pow(1 + rate, i + 1), 0); },
  };
  FN['STDEV.S'] = FN.STDEV; FN['STDEV.P'] = FN.STDEVP; FN['VAR.S'] = FN.VAR; FN['VAR.P'] = FN.VARP;
  FN['MODE.SNGL'] = FN.MODE; FN.AVG = FN.AVERAGE;

  // Aggregates treat a single-cell reference like a one-cell range, so
  // text in a referenced cell is skipped instead of causing #VALUE!.
  const REF_AS_RANGE = new Set(['SUM', 'PRODUCT', 'AVERAGE', 'AVERAGEA', 'MIN', 'MAX', 'COUNT', 'COUNTA', 'COUNTBLANK',
    'MEDIAN', 'MODE', 'STDEV', 'STDEVP', 'VAR', 'VARP', 'STDEV.S', 'STDEV.P', 'VAR.S', 'VAR.P', 'CONCAT', 'TEXTJOIN', 'AND', 'OR', 'XOR', 'NPV']);

  // Functions whose arguments are evaluated lazily (receive AST nodes).
  const LAZY = {
    IF: (args, ev) => {
      if (args.length < 2) throw ERR.VALUE;
      const c = ev.scalar(args[0]);
      if (isErr(c)) return c;
      const b = toBool(c);
      if (isErr(b)) return b;
      if (b) return args[1].type === 'missing' ? 0 : ev.scalar(args[1]);
      if (args.length < 3) return false;
      return args[2].type === 'missing' ? 0 : ev.scalar(args[2]);
    },
    IFS: (args, ev) => {
      for (let i = 0; i + 1 < args.length; i += 2) {
        const c = ev.scalar(args[i]);
        if (isErr(c)) return c;
        const b = toBool(c);
        if (isErr(b)) return b;
        if (b) return ev.scalar(args[i + 1]);
      }
      return ERR.NA;
    },
    IFERROR: (args, ev) => { const v = ev.scalar(args[0]); return isErr(v) ? (args[1] ? ev.scalar(args[1]) : '') : v; },
    IFNA: (args, ev) => { const v = ev.scalar(args[0]); return v === ERR.NA ? (args[1] ? ev.scalar(args[1]) : '') : v; },
    SWITCH: (args, ev) => {
      const v = ev.scalar(args[0]);
      if (isErr(v)) return v;
      let i = 1;
      for (; i + 1 < args.length; i += 2) {
        const c = ev.scalar(args[i]);
        if (compare(v, c) === 0 && typeRank(v) === typeRank(c)) return ev.scalar(args[i + 1]);
      }
      return i < args.length ? ev.scalar(args[i]) : ERR.NA;
    },
    ROW: (args, ev) => {
      if (!args.length) return ev.here.r + 1;
      const n = args[0];
      if (n.type === 'ref') return n.r + 1;
      if (n.type === 'range') return n.r1 + 1;
      return ERR.VALUE;
    },
    COLUMN: (args, ev) => {
      if (!args.length) return ev.here.c + 1;
      const n = args[0];
      if (n.type === 'ref') return n.c + 1;
      if (n.type === 'range') return n.c1 + 1;
      return ERR.VALUE;
    },
    ISFORMULA: () => false,
  };

  /* Short descriptions used by the Insert Function dialog. */
  const DOCS = {
    SUM: ['SUM(number1, [number2], …)', 'Adds numbers and ranges.', 'Math'],
    AVERAGE: ['AVERAGE(number1, …)', 'Arithmetic mean of the numbers.', 'Statistics'],
    MIN: ['MIN(number1, …)', 'Smallest number.', 'Statistics'],
    MAX: ['MAX(number1, …)', 'Largest number.', 'Statistics'],
    COUNT: ['COUNT(value1, …)', 'Counts cells that contain numbers.', 'Statistics'],
    COUNTA: ['COUNTA(value1, …)', 'Counts cells that are not empty.', 'Statistics'],
    COUNTBLANK: ['COUNTBLANK(range)', 'Counts empty cells.', 'Statistics'],
    MEDIAN: ['MEDIAN(number1, …)', 'Middle value.', 'Statistics'],
    STDEV: ['STDEV(number1, …)', 'Sample standard deviation.', 'Statistics'],
    LARGE: ['LARGE(range, k)', 'The k-th largest value.', 'Statistics'],
    SMALL: ['SMALL(range, k)', 'The k-th smallest value.', 'Statistics'],
    RANK: ['RANK(number, range, [ascending])', 'Position of a number in a list.', 'Statistics'],
    ROUND: ['ROUND(number, digits)', 'Rounds to a number of digits.', 'Math'],
    ROUNDUP: ['ROUNDUP(number, digits)', 'Rounds away from zero.', 'Math'],
    ROUNDDOWN: ['ROUNDDOWN(number, digits)', 'Rounds toward zero.', 'Math'],
    INT: ['INT(number)', 'Rounds down to an integer.', 'Math'],
    MOD: ['MOD(number, divisor)', 'Remainder after division.', 'Math'],
    ABS: ['ABS(number)', 'Absolute value.', 'Math'],
    SQRT: ['SQRT(number)', 'Square root.', 'Math'],
    POWER: ['POWER(number, power)', 'Raises a number to a power.', 'Math'],
    PRODUCT: ['PRODUCT(number1, …)', 'Multiplies numbers.', 'Math'],
    SUMPRODUCT: ['SUMPRODUCT(range1, range2, …)', 'Sum of the products of matching cells.', 'Math'],
    RANDBETWEEN: ['RANDBETWEEN(low, high)', 'Random whole number between two values.', 'Math'],
    IF: ['IF(test, value_if_true, [value_if_false])', 'Picks a value depending on a test.', 'Logic'],
    IFS: ['IFS(test1, value1, test2, value2, …)', 'Value for the first test that is TRUE.', 'Logic'],
    IFERROR: ['IFERROR(value, value_if_error)', 'Replaces an error with another value.', 'Logic'],
    AND: ['AND(test1, …)', 'TRUE when every test is TRUE.', 'Logic'],
    OR: ['OR(test1, …)', 'TRUE when any test is TRUE.', 'Logic'],
    NOT: ['NOT(test)', 'Reverses TRUE and FALSE.', 'Logic'],
    SWITCH: ['SWITCH(value, match1, result1, …, [default])', 'Result for the first matching value.', 'Logic'],
    SUMIF: ['SUMIF(range, criteria, [sum_range])', 'Adds the cells that meet a condition.', 'Conditional'],
    SUMIFS: ['SUMIFS(sum_range, range1, criteria1, …)', 'Adds cells that meet several conditions.', 'Conditional'],
    COUNTIF: ['COUNTIF(range, criteria)', 'Counts the cells that meet a condition.', 'Conditional'],
    COUNTIFS: ['COUNTIFS(range1, criteria1, …)', 'Counts cells that meet several conditions.', 'Conditional'],
    AVERAGEIF: ['AVERAGEIF(range, criteria, [average_range])', 'Average of the cells that meet a condition.', 'Conditional'],
    VLOOKUP: ['VLOOKUP(key, table, column, [approximate])', 'Looks down the first column of a table.', 'Lookup'],
    HLOOKUP: ['HLOOKUP(key, table, row, [approximate])', 'Looks across the first row of a table.', 'Lookup'],
    XLOOKUP: ['XLOOKUP(key, lookup_range, return_range, [if_not_found])', 'Finds a key and returns the matching value.', 'Lookup'],
    INDEX: ['INDEX(range, row, [column])', 'Value at a position in a range.', 'Lookup'],
    MATCH: ['MATCH(key, range, [type])', 'Position of a value in a range.', 'Lookup'],
    CHOOSE: ['CHOOSE(index, value1, value2, …)', 'Picks a value from a list by position.', 'Lookup'],
    CONCAT: ['CONCAT(text1, …)', 'Joins text together.', 'Text'],
    TEXTJOIN: ['TEXTJOIN(delimiter, ignore_empty, text1, …)', 'Joins text with a delimiter.', 'Text'],
    LEN: ['LEN(text)', 'Number of characters.', 'Text'],
    UPPER: ['UPPER(text)', 'Converts to upper case.', 'Text'],
    LOWER: ['LOWER(text)', 'Converts to lower case.', 'Text'],
    PROPER: ['PROPER(text)', 'Capitalises Each Word.', 'Text'],
    TRIM: ['TRIM(text)', 'Removes extra spaces.', 'Text'],
    LEFT: ['LEFT(text, [count])', 'Characters from the start.', 'Text'],
    RIGHT: ['RIGHT(text, [count])', 'Characters from the end.', 'Text'],
    MID: ['MID(text, start, count)', 'Characters from the middle.', 'Text'],
    FIND: ['FIND(find, within, [start])', 'Position of text (case-sensitive).', 'Text'],
    SUBSTITUTE: ['SUBSTITUTE(text, old, new, [instance])', 'Replaces text.', 'Text'],
    TEXT: ['TEXT(number, format)', 'Formats a number as text, e.g. "#,##0.00".', 'Text'],
    VALUE: ['VALUE(text)', 'Converts text to a number.', 'Text'],
    TODAY: ['TODAY()', "Today's date.", 'Date'],
    NOW: ['NOW()', 'Current date and time.', 'Date'],
    DATE: ['DATE(year, month, day)', 'Builds a date.', 'Date'],
    YEAR: ['YEAR(date)', 'Year of a date.', 'Date'],
    MONTH: ['MONTH(date)', 'Month of a date (1–12).', 'Date'],
    DAY: ['DAY(date)', 'Day of the month.', 'Date'],
    WEEKDAY: ['WEEKDAY(date, [type])', 'Day of the week as a number.', 'Date'],
    DAYS: ['DAYS(end, start)', 'Days between two dates.', 'Date'],
    PMT: ['PMT(rate, periods, present_value)', 'Loan payment per period.', 'Finance'],
    FV: ['FV(rate, periods, payment, [pv])', 'Future value of an investment.', 'Finance'],
    PV: ['PV(rate, periods, payment)', 'Present value of an investment.', 'Finance'],
    NPV: ['NPV(rate, value1, …)', 'Net present value of cash flows.', 'Finance'],
  };

  const DATE_FUNCS = new Set(['TODAY', 'DATE', 'EDATE']);
  const DATETIME_FUNCS = new Set(['NOW']);
  function resultHint(ast) {
    if (!ast) return null;
    if (ast.type === 'func' && DATE_FUNCS.has(ast.name)) return 'date';
    if (ast.type === 'func' && DATETIME_FUNCS.has(ast.name)) return 'datetime';
    if (ast.type === 'bin' && (ast.op === '+' || ast.op === '-')) return resultHint(ast.a) === 'date' ? 'date' : null;
    return null;
  }

  /* ================================================================ Evaluator */

  /* book: { sheets: [{ name, cells: { A1: { v: 'raw text' } } }] }
     Returns an evaluator with a per-recalculation cache. */
  const astCache = new Map();
  function getAst(src) {
    let entry = astCache.get(src);
    if (!entry) {
      try { entry = { ast: parse(src) }; } catch (e) { entry = { error: e }; }
      if (astCache.size > 5000) astCache.clear();
      astCache.set(src, entry);
    }
    return entry;
  }

  /* Typed dates: 2026-11-28 or 11/28/2026. Returns a serial or null. */
  function parseDateText(s) {
    const t = String(s).trim();
    let m = /^(\d{4})-(\d{1,2})-(\d{1,2})$/.exec(t);
    let y, mo, d;
    if (m) { y = +m[1]; mo = +m[2]; d = +m[3]; }
    else if ((m = /^(\d{1,2})\/(\d{1,2})\/(\d{4})$/.exec(t))) { mo = +m[1]; d = +m[2]; y = +m[3]; }
    else return null;
    if (mo < 1 || mo > 12 || d < 1 || d > 31) return null;
    const serial = dateToSerial(y, mo, d);
    return serialToDate(serial).getUTCDate() === d ? serial : null;
  }
  function literalHint(raw) {
    return typeof raw === 'string' && !isFormula(raw) && parseDateText(raw) != null ? 'date' : null;
  }

  function parseLiteral(raw) {
    if (raw == null) return null;
    const s = String(raw);
    if (s === '') return null;
    if (s[0] === "'") return s.slice(1);
    const n = parseNumberText(s);
    if (n != null) return n;
    const dt = parseDateText(s);
    if (dt != null) return dt;
    if (/^true$/i.test(s.trim())) return true;
    if (/^false$/i.test(s.trim())) return false;
    if (ERR_BY_CODE[s.trim().toUpperCase()]) return ERR_BY_CODE[s.trim().toUpperCase()];
    return s;
  }

  function isFormula(raw) { return typeof raw === 'string' && raw.length > 1 && raw[0] === '='; }

  function createEvaluator(book) {
    const cache = new Map();
    const inProgress = new Set();
    const sheetIdx = new Map();
    book.sheets.forEach((s, i) => sheetIdx.set(s.name.toLowerCase(), i));

    function resolveSheet(name, fallback) {
      if (name == null) return fallback;
      const i = sheetIdx.get(name.toLowerCase());
      return i == null ? -1 : i;
    }

    function cellValue(si, c, r) {
      const key = si + '!' + c + ',' + r;
      if (cache.has(key)) return cache.get(key);
      if (inProgress.has(key)) return ERR.CIRC;
      const sheet = book.sheets[si];
      const cell = sheet && sheet.cells[cellName(c, r)];
      let v;
      if (!cell || cell.v == null || cell.v === '') v = null;
      else if (cell.s && cell.s.fmt === 'text') v = String(cell.v);
      else if (isFormula(cell.v)) {
        inProgress.add(key);
        const entry = getAst(cell.v.slice(1));
        if (entry.error) v = ERR.ERROR;
        else {
          v = evalNode(entry.ast, { si, c, r });
          if (v instanceof Range) v = v.height === 1 && v.width === 1 ? v.rows[0][0] : ERR.VALUE;
          if (v == null) v = 0;
          if (typeof v === 'number' && !isFinite(v)) v = ERR.NUM;
        }
        inProgress.delete(key);
      } else v = parseLiteral(cell.v);
      cache.set(key, v);
      return v;
    }

    function rangeValues(si, c1, r1, c2, r2) {
      const rows = [];
      for (let r = r1; r <= r2; r++) {
        const row = [];
        for (let c = c1; c <= c2; c++) row.push(cellValue(si, c, r));
        rows.push(row);
      }
      return new Range(rows);
    }

    function evalNode(n, here) {
      switch (n.type) {
        case 'num': case 'str': case 'bool': return n.v;
        case 'err': return n.v;
        case 'missing': return MISSING;
        case 'name': return ERR.NAME;
        case 'ref': {
          const si = resolveSheet(n.sheet, here.si);
          if (si < 0) return ERR.REF;
          return cellValue(si, n.c, n.r);
        }
        case 'range': {
          const si = resolveSheet(n.sheet, here.si);
          if (si < 0) return ERR.REF;
          if ((n.r2 - n.r1 + 1) * (n.c2 - n.c1 + 1) > 200000) return ERR.NUM;
          return rangeValues(si, n.c1, n.r1, n.c2, n.r2);
        }
        case 'un': {
          const v = scalar(n.a, here);
          if (isErr(v)) return v;
          const x = toNum(v);
          if (isErr(x)) return x;
          return n.op === '-' ? -x : x;
        }
        case 'pct': {
          const x = toNum(scalar(n.a, here));
          return isErr(x) ? x : x / 100;
        }
        case 'bin': return binary(n.op, scalar(n.a, here), scalar(n.b, here));
        case 'func': {
          const name = n.name;
          if (LAZY[name]) {
            try { return LAZY[name](n.args, { scalar: (x) => scalar(x, here), here }); } catch (e) { if (isErr(e)) return e; throw e; }
          }
          const fn = FN[name];
          if (!fn) return ERR.NAME;
          const args = n.args.map((a) => (a.type === 'ref' && REF_AS_RANGE.has(name)
            ? (() => { const v = evalNode(a, here); return isErr(v) && v === ERR.REF ? v : new Range([[v]]); })()
            : evalNode(a, here)));
          // Errors in direct (non-range) arguments propagate, except for
          // the IS* family which inspects them.
          if (!name.startsWith('IS')) {
            for (const a of args) if (isErr(a)) return a;
          }
          try {
            const v = fn(args);
            return v;
          } catch (e) {
            if (isErr(e)) return e;
            return ERR.VALUE;
          }
        }
      }
      return ERR.VALUE;
    }

    function scalar(node, here) {
      const v = evalNode(node, here);
      if (v instanceof Range) {
        if (v.height === 1 && v.width === 1) return v.rows[0][0];
        // Implicit intersection with the formula's row or column.
        if (node.type === 'range') {
          if (v.width === 1 && here.r >= node.r1 && here.r <= node.r2) return v.rows[here.r - node.r1][0];
          if (v.height === 1 && here.c >= node.c1 && here.c <= node.c2) return v.rows[0][here.c - node.c1];
        }
        return ERR.VALUE;
      }
      if (v === MISSING) return null;
      return v;
    }

    return {
      value(si, c, r) { return cellValue(si, c, r); },
      evaluate(src, si, c, r) {
        const entry = getAst(src);
        if (entry.error) return ERR.ERROR;
        const v = evalNode(entry.ast, { si: si || 0, c: c || 0, r: r || 0 });
        return v instanceof Range ? (v.height === 1 && v.width === 1 ? v.rows[0][0] : ERR.VALUE) : v;
      },
    };
  }

  function binary(op, a, b) {
    if (isErr(a)) return a;
    if (isErr(b)) return b;
    if (op === '&') return toStr(a) + toStr(b);
    if (op === '=' || op === '<>' || op === '<' || op === '>' || op === '<=' || op === '>=') {
      const c = compare(a, b);
      switch (op) {
        case '=': return c === 0;
        case '<>': return c !== 0;
        case '<': return c < 0;
        case '>': return c > 0;
        case '<=': return c <= 0;
        case '>=': return c >= 0;
      }
    }
    const x = toNum(a); if (isErr(x)) return x;
    const y = toNum(b); if (isErr(y)) return y;
    switch (op) {
      case '+': return x + y;
      case '-': return x - y;
      case '*': return x * y;
      case '/': return y === 0 ? ERR.DIV0 : x / y;
      case '^': { const r = Math.pow(x, y); return isFinite(r) ? r : ERR.NUM; }
    }
    return ERR.VALUE;
  }

  /* ================================================================ Reference rewriting */

  function formatRefText(sheetText, ref) {
    return sheetText + (ref.absC ? '$' : '') + indexToCol(ref.c) + (ref.absR ? '$' : '') + (ref.r + 1);
  }

  /* Rewrites every reference in a formula. `fn(ref, sheetName)` returns a
     new ref, or null for #REF!. Range tokens are passed to `rangeFn` when
     given. Text outside references is preserved exactly. */
  function rewrite(formula, fn, rangeFn) {
    if (!isFormula(formula)) return formula;
    const body = formula.slice(1);
    let toks;
    try { toks = tokenize(body); } catch (e) { return formula; }
    let out = '';
    let last = 0;
    for (const t of toks) {
      if (t.t !== 'ref' && t.t !== 'range') continue;
      out += body.slice(last, t.s);
      if (t.t === 'ref') {
        const nr = fn({ ...t.ref }, t.sheet);
        out += nr ? formatRefText(t.sheetText, nr) : t.sheetText + '#REF!';
      } else {
        const res = rangeFn ? rangeFn({ ...t.a }, { ...t.b }, t.sheet) : [fn({ ...t.a }, t.sheet), fn({ ...t.b }, t.sheet)];
        if (!res || !res[0] || !res[1]) out += t.sheetText + '#REF!';
        else out += formatRefText(t.sheetText, res[0]) + ':' + formatRefText('', res[1]);
      }
      last = t.e;
    }
    out += body.slice(last);
    return '=' + out;
  }

  /* Copy/paste: moves relative references by (dr, dc). */
  function shiftFormula(formula, dr, dc) {
    if (!dr && !dc) return formula;
    return rewrite(formula, (ref) => {
      if (!ref.absR) ref.r += dr;
      if (!ref.absC) ref.c += dc;
      return ref.r < 0 || ref.c < 0 ? null : ref;
    });
  }

  /* Inserting or deleting rows/columns on `targetSheet` while the formula
     lives on `formulaSheet`. op: { axis: 'row'|'col', index, count, kind: 'insert'|'delete' } */
  function adjustFormula(formula, op, formulaSheet, targetSheet) {
    const affects = (sheetName) => (sheetName == null ? formulaSheet : sheetName).toLowerCase() === targetSheet.toLowerCase();
    const key = op.axis === 'row' ? 'r' : 'c';
    const { index, count } = op;
    const moveOne = (ref) => {
      const v = ref[key];
      if (op.kind === 'insert') { if (v >= index) ref[key] = v + count; return ref; }
      if (v >= index && v < index + count) return null;
      if (v >= index + count) ref[key] = v - count;
      return ref;
    };
    return rewrite(formula,
      (ref, sheet) => (affects(sheet) ? moveOne(ref) : ref),
      (a, b, sheet) => {
        if (!affects(sheet)) return [a, b];
        const lo = Math.min(a[key], b[key]);
        const hi = Math.max(a[key], b[key]);
        let nlo = lo, nhi = hi;
        if (op.kind === 'insert') {
          if (lo >= index) nlo += count;
          if (hi >= index) nhi += count;
        } else {
          const end = index + count - 1;
          if (lo >= index && hi <= end) return null;
          if (lo > end) nlo -= count; else if (lo >= index) nlo = index;
          if (hi > end) nhi -= count; else if (hi >= index) nhi = index - 1;
        }
        const first = a[key] <= b[key] ? a : b;
        const second = first === a ? b : a;
        first[key] = nlo; second[key] = nhi;
        return [a, b];
      });
  }

  function renameSheetInFormula(formula, oldName, newName) {
    if (!isFormula(formula)) return formula;
    const body = formula.slice(1);
    let toks;
    try { toks = tokenize(body); } catch (e) { return formula; }
    let out = '', last = 0;
    for (const t of toks) {
      if ((t.t === 'ref' || t.t === 'range') && t.sheet && t.sheet.toLowerCase() === oldName.toLowerCase()) {
        out += body.slice(last, t.s) + quoteSheet(newName) + '!' + body.slice(t.s + t.sheetText.length, t.e);
        last = t.e;
      }
    }
    return '=' + out + body.slice(last);
  }

  /* Why Awfxel can't evaluate a formula (text without the "="), or null
     when it can: a syntax it doesn't know, a function it lacks, or a
     defined name. Used when importing workbooks from other apps. */
  function unsupported(src) {
    let ast;
    try { ast = parse(src); } catch (e) { return 'syntax'; }
    let reason = null;
    (function walk(n) {
      if (!n || reason) return;
      if (n.type === 'func' && !FN[n.name] && !LAZY[n.name]) reason = n.name;
      else if (n.type === 'name') reason = n.name;
      if (n.args) n.args.forEach(walk);
      if (n.a) walk(n.a);
      if (n.b) walk(n.b);
    })(ast);
    return reason;
  }

  /* Swaps defined names for what they stand for. `lookup(NAME)` returns
     replacement text or null. `src` has no leading "=". */
  function replaceNames(src, lookup) {
    let toks;
    try { toks = tokenize(src); } catch (e) { return src; }
    let out = '', last = 0;
    for (const t of toks) {
      if (t.t !== 'name') continue;
      const rep = lookup(t.v);
      if (rep == null) continue;
      out += src.slice(last, t.s) + rep;
      last = t.e;
    }
    return last ? out + src.slice(last) : src;
  }

  /* References in a formula, for highlighting while editing. */
  function references(formula) {
    if (!isFormula(formula)) return [];
    let toks;
    try { toks = tokenize(formula.slice(1)); } catch (e) { return []; }
    return toks.filter((t) => t.t === 'ref' || t.t === 'range').map((t) => (t.t === 'ref'
      ? { sheet: t.sheet, c1: t.ref.c, r1: t.ref.r, c2: t.ref.c, r2: t.ref.r, s: t.s + 1, e: t.e + 1 }
      : { sheet: t.sheet, c1: Math.min(t.a.c, t.b.c), r1: Math.min(t.a.r, t.b.r), c2: Math.max(t.a.c, t.b.c), r2: Math.max(t.a.r, t.b.r), s: t.s + 1, e: t.e + 1 }));
  }

  /* ================================================================ Display formatting */

  // Intl formatters are slow to create, so reuse one per decimal count.
  const numberFormats = new Map();
  const dateFormats = {};
  function dateFmt(kind) {
    if (!dateFormats[kind]) {
      const opts = kind === 'date' ? { year: 'numeric', month: 'short', day: 'numeric', timeZone: 'UTC' }
        : kind === 'time' ? { hour: 'numeric', minute: '2-digit', timeZone: 'UTC' }
          : { year: 'numeric', month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit', timeZone: 'UTC' };
      dateFormats[kind] = new Intl.DateTimeFormat('en-US', opts);
    }
    return dateFormats[kind];
  }
  function fixed(n, d) {
    let f = numberFormats.get(d);
    if (!f) { f = new Intl.NumberFormat('en-US', { minimumFractionDigits: d, maximumFractionDigits: d }); numberFormats.set(d, f); }
    return f.format(n);
  }

  function formatValue(v, style, hint) {
    const s = style || {};
    if (v == null) return '';
    if (isErr(v)) return v.code;
    if (typeof v === 'boolean') return v ? 'TRUE' : 'FALSE';
    if (typeof v === 'string') return v;
    if (typeof v !== 'number') return String(v);
    let fmt = s.fmt || 'general';
    if (fmt === 'general' && hint) fmt = hint;
    const dec = s.dec;
    switch (fmt) {
      case 'number': {
        const d = dec == null ? 2 : dec;
        return fixed(v, d);
      }
      case 'currency': {
        const d = dec == null ? 2 : dec;
        const t = fixed(Math.abs(v), d);
        const sym = s.sym || '$';
        return sym.length > 1 || /^[A-Za-z]/.test(sym) ? (v < 0 ? '-' : '') + t + ' ' + sym : (v < 0 ? '-' : '') + sym + t;
      }
      case 'percent': {
        const d = dec == null ? 0 : dec;
        return (v * 100).toFixed(d) + '%';
      }
      case 'date': {
        if (v < -657434 || v > 2958465) return '#####';
        return dateFmt('date').format(serialToDate(v));
      }
      case 'datetime': {
        if (v < -657434 || v > 2958465) return '#####';
        return dateFmt('datetime').format(serialToDate(v));
      }
      case 'time': {
        return dateFmt('time').format(serialToDate(v - Math.floor(v)));
      }
      case 'text': return fmtNumberGeneral(v);
      default: {
        if (dec != null) return v.toFixed(dec);
        const g = fmtNumberGeneral(v);
        if (g.length > 12 && !/e/.test(g)) {
          const intLen = String(Math.trunc(Math.abs(v))).length;
          if (intLen < 12) return String(parseFloat(v.toFixed(Math.max(0, 11 - intLen))));
        }
        return g;
      }
    }
  }

  return {
    ERR, FErr, isErr, ParseError, Range,
    tokenize, parse, createEvaluator, parseLiteral, parseNumberText, isFormula,
    shiftFormula, adjustFormula, renameSheetInFormula, references, rewrite, unsupported, replaceNames,
    formatValue, resultHint, literalHint, parseDateText, getAst,
    colToIndex, indexToCol, cellName, parseCellName, parseRangeName, rangeName, quoteSheet,
    dateToSerial, serialToDate, compare, toNum, toStr,
    functionNames: () => Object.keys(FN).concat(Object.keys(LAZY)).filter((n) => !n.includes('.')).sort(),
    DOCS,
  };
});
