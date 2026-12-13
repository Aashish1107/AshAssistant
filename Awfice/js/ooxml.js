/* AwfOOXML: converts Word (.docx) files to Awford documents and Excel
   (.xlsx) files to Awfxel workbooks. Uses AwfZip to unpack the file and
   the browser's DOMParser to read the XML parts inside it. */
(function () {
  'use strict';

  const Zip = window.AwfZip;
  const F = window.AwfFormula;

  // Errors whose message is written for the person opening the file.
  class ImportProblem extends Error {
    constructor(message) { super(message); this.name = 'ImportProblem'; this.friendly = true; }
  }

  /* ================================================================ XML helpers
     OOXML uses namespace prefixes (w:, a:, r:…), and "Strict" files use
     different namespace URIs, so everything matches on local names. */

  function parseXML(text) {
    if (text == null) return null;
    const doc = new DOMParser().parseFromString(text, 'application/xml');
    if (doc.getElementsByTagName('parsererror').length) throw new ImportProblem('Part of the file is damaged.');
    return doc;
  }
  const kids = (el, name) => {
    const out = [];
    if (!el) return out;
    for (let c = el.firstElementChild; c; c = c.nextElementSibling) if (!name || c.localName === name) out.push(c);
    return out;
  };
  const kid = (el, name) => {
    if (!el) return null;
    for (let c = el.firstElementChild; c; c = c.nextElementSibling) if (c.localName === name) return c;
    return null;
  };
  const all = (el, name) => (el ? [...el.getElementsByTagNameNS('*', name)] : []);
  const attr = (el, name) => {
    if (!el) return null;
    for (const a of el.attributes) if (a.localName === name) return a.value;
    return null;
  };
  const val = (el, name) => attr(kid(el, name), 'val');
  // On/off properties: <w:b/> is on, <w:b w:val="0"/> or "false" is off.
  const onOff = (el, name) => {
    const k = kid(el, name);
    if (!k) return undefined;
    const v = attr(k, 'val');
    return !(v === '0' || v === 'false' || v === 'off' || v === 'none');
  };
  const esc = (s) => String(s).replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));

  /* ================================================================ Package helpers */

  function resolvePath(dir, target) {
    if (target.startsWith('/')) return target.slice(1);
    const out = [];
    for (const p of (dir + target).split('/')) {
      if (p === '..') out.pop();
      else if (p && p !== '.') out.push(p);
    }
    return out.join('/');
  }

  /* Relationships of a part: { rId: { type, target, path, external } } */
  function relsOf(zip, part) {
    const slash = part.lastIndexOf('/');
    const dir = slash >= 0 ? part.slice(0, slash + 1) : '';
    const file = part ? dir + '_rels/' + part.slice(slash + 1) + '.rels' : '_rels/.rels';
    const map = {};
    const xml = parseXML(zip.text(file));
    if (!xml) return map;
    for (const r of all(xml, 'Relationship')) {
      const external = attr(r, 'TargetMode') === 'External';
      const target = attr(r, 'Target') || '';
      map[attr(r, 'Id')] = { type: attr(r, 'Type') || '', target, external, path: external ? null : resolvePath(dir, target) };
    }
    return map;
  }
  const relOfType = (rels, suffix) => Object.values(rels).find((r) => r.type.endsWith('/' + suffix)) || null;

  function openPackage(buffer, kind) {
    let zip;
    try {
      zip = Zip.read(buffer);
    } catch (e) {
      if (e.code === 'cfb') {
        throw new ImportProblem(kind === 'word'
          ? 'This is an older .doc file or a password-protected document. In Word, use File › Save As and choose Word Document (.docx), then open that copy.'
          : 'This is an older .xls file or a password-protected workbook. In Excel, use File › Save As and choose Excel Workbook (.xlsx), then open that copy.');
      }
      if (e.code === 'encrypted') throw new ImportProblem('This file is password-protected. Remove the password in ' + (kind === 'word' ? 'Word' : 'Excel') + ', then try again.');
      throw new ImportProblem('This file couldn’t be read. It may be damaged or not a real ' + (kind === 'word' ? '.docx' : '.xlsx') + ' file.');
    }
    const main = relOfType(relsOf(zip, ''), 'officeDocument');
    const mainPath = main ? main.path : kind === 'word' ? 'word/document.xml' : 'xl/workbook.xml';
    if (!zip.has(mainPath)) throw new ImportProblem('This doesn’t look like ' + (kind === 'word' ? 'a Word document.' : 'an Excel workbook.'));
    return { zip, mainPath };
  }

  /* ================================================================ Colours */

  function hexToRgb(hex) {
    const n = parseInt(hex, 16);
    return [(n >> 16) & 255, (n >> 8) & 255, n & 255];
  }
  function rgbToHex([r, g, b]) {
    return '#' + [r, g, b].map((v) => Math.max(0, Math.min(255, Math.round(v))).toString(16).padStart(2, '0')).join('');
  }
  /* Excel/Word tint: negative darkens, positive lightens (applied to HSL lightness). */
  function applyTint(hex, tint) {
    if (!tint) return '#' + hex.toLowerCase();
    let [r, g, b] = hexToRgb(hex).map((v) => v / 255);
    const max = Math.max(r, g, b), min = Math.min(r, g, b);
    let h = 0, s = 0, l = (max + min) / 2;
    if (max !== min) {
      const d = max - min;
      s = l > 0.5 ? d / (2 - max - min) : d / (max + min);
      h = max === r ? (g - b) / d + (g < b ? 6 : 0) : max === g ? (b - r) / d + 2 : (r - g) / d + 4;
      h /= 6;
    }
    l = tint < 0 ? l * (1 + tint) : l * (1 - tint) + tint;
    const hue = (p, q, t) => {
      if (t < 0) t += 1;
      if (t > 1) t -= 1;
      if (t < 1 / 6) return p + (q - p) * 6 * t;
      if (t < 1 / 2) return q;
      if (t < 2 / 3) return p + (q - p) * (2 / 3 - t) * 6;
      return p;
    };
    if (s === 0) [r, g, b] = [l, l, l];
    else {
      const q = l < 0.5 ? l * (1 + s) : l + s - l * s;
      const p = 2 * l - q;
      [r, g, b] = [hue(p, q, h + 1 / 3), hue(p, q, h), hue(p, q, h - 1 / 3)];
    }
    return rgbToHex([r * 255, g * 255, b * 255]);
  }

  function readTheme(zip, path) {
    const out = { colors: {}, majorFont: null, minorFont: null };
    const xml = path && parseXML(zip.text(path));
    if (!xml) return out;
    const scheme = all(xml, 'clrScheme')[0];
    for (const c of kids(scheme)) {
      const srgb = kid(c, 'srgbClr'), sys = kid(c, 'sysClr');
      out.colors[c.localName] = srgb ? attr(srgb, 'val') : sys ? attr(sys, 'lastClr') || (c.localName === 'dk1' ? '000000' : 'FFFFFF') : null;
    }
    const major = all(xml, 'majorFont')[0], minor = all(xml, 'minorFont')[0];
    out.majorFont = attr(kid(major, 'latin'), 'typeface') || null;
    out.minorFont = attr(kid(minor, 'latin'), 'typeface') || null;
    return out;
  }

  const SERIF = /times|cambria|georgia|garamond|palatino|book antiqua|baskerville|serif|minion|caslon|bodoni/i;
  const MONO = /courier|consolas|mono|menlo|lucida console/i;
  function fontStack(name) {
    if (!name) return null;
    const generic = MONO.test(name) ? 'monospace' : SERIF.test(name) ? 'serif' : 'sans-serif';
    return `"${name.replace(/"/g, '')}", ${generic}`;
  }

  function base64(bytes) {
    let s = '';
    for (let i = 0; i < bytes.length; i += 0x8000) s += String.fromCharCode.apply(null, bytes.subarray(i, i + 0x8000));
    return btoa(s);
  }
  const IMAGE_TYPES = { png: 'image/png', jpg: 'image/jpeg', jpeg: 'image/jpeg', gif: 'image/gif', bmp: 'image/bmp', webp: 'image/webp', svg: 'image/svg+xml' };

  /* ================================================================ Word (.docx) */

  const HIGHLIGHT = {
    yellow: '#ffff00', green: '#00ff00', cyan: '#00ffff', magenta: '#ff00ff', blue: '#0000ff', red: '#ff0000',
    darkBlue: '#000080', darkCyan: '#008080', darkGreen: '#008000', darkMagenta: '#800080', darkRed: '#800000',
    darkYellow: '#808000', darkGray: '#808080', lightGray: '#c0c0c0', black: '#000000', white: '#ffffff',
  };
  const WORD_THEME_COLOR = { text1: 'dk1', dark1: 'dk1', text2: 'dk2', dark2: 'dk2', background1: 'lt1', light1: 'lt1', background2: 'lt2', light2: 'lt2', hyperlink: 'hlink', followedHyperlink: 'folHlink' };

  /* Run properties → a small plain object. Undefined means "not set here". */
  function readRunProps(rPr, ctx) {
    const p = {};
    if (!rPr) return p;
    p.b = onOff(rPr, 'b');
    p.i = onOff(rPr, 'i');
    const u = kid(rPr, 'u');
    if (u) p.u = attr(u, 'val') !== 'none';
    const strike = onOff(rPr, 'strike'), dstrike = onOff(rPr, 'dstrike');
    if (strike !== undefined || dstrike !== undefined) p.s = !!(strike || dstrike);
    p.caps = onOff(rPr, 'caps');
    p.smallCaps = onOff(rPr, 'smallCaps');
    p.vanish = onOff(rPr, 'vanish');
    const va = val(rPr, 'vertAlign');
    if (va) p.va = va;
    const color = kid(rPr, 'color');
    if (color) {
      const v = attr(color, 'val');
      const theme = attr(color, 'themeColor');
      if (v && v !== 'auto' && /^[0-9a-f]{6}$/i.test(v)) p.color = '#' + v.toLowerCase();
      else if (theme && ctx) {
        const key = WORD_THEME_COLOR[theme] || theme;
        const hex = ctx.theme.colors[key];
        if (hex) p.color = applyTint(hex, 0);
      } else if (v === 'auto') p.color = null;
    }
    const hl = val(rPr, 'highlight');
    if (hl && HIGHLIGHT[hl]) p.bg = HIGHLIGHT[hl];
    const shd = attr(kid(rPr, 'shd'), 'fill');
    if (!p.bg && shd && /^[0-9a-f]{6}$/i.test(shd) && shd.toLowerCase() !== 'ffffff') p.bg = '#' + shd.toLowerCase();
    const sz = val(rPr, 'sz');
    if (sz) p.sz = +sz / 2;
    const fonts = kid(rPr, 'rFonts');
    if (fonts) {
      let name = attr(fonts, 'ascii') || attr(fonts, 'hAnsi');
      const themeFont = attr(fonts, 'asciiTheme') || attr(fonts, 'hAnsiTheme');
      if (!name && themeFont && ctx) name = /major/i.test(themeFont) ? ctx.theme.majorFont : ctx.theme.minorFont;
      if (name) p.font = name;
    }
    for (const k of Object.keys(p)) if (p[k] === undefined) delete p[k];
    return p;
  }

  function styleTagFor(name) {
    const n = (name || '').toLowerCase();
    if (n === 'title') return 'h1';
    let m = /^heading\s*(\d)$/.exec(n);
    if (m) return +m[1] === 1 ? 'h2' : +m[1] === 2 ? 'h3' : 'h4';
    if (n === 'subtitle') return 'subtitle';
    if (n === 'quote' || n === 'intense quote' || n === 'block text') return 'blockquote';
    if (n === 'html preformatted' || n === 'code' || n === 'plain text' || n === 'source text' || n === 'preformatted text') return 'pre';
    return null;
  }

  function readStyles(zip, path, ctx) {
    const styles = { byId: {}, defaultPara: null, defaults: {} };
    const xml = path && parseXML(zip.text(path));
    if (!xml) return styles;
    styles.defaults = readRunProps(kid(all(xml, 'rPrDefault')[0], 'rPr'), ctx);
    for (const s of all(xml, 'style')) {
      const id = attr(s, 'styleId');
      if (!id) continue;
      const def = attr(s, 'default');
      const st = {
        id,
        type: attr(s, 'type'),
        name: val(s, 'name') || id,
        basedOn: val(s, 'basedOn'),
        rPr: readRunProps(kid(s, 'rPr'), ctx),
        pPr: kid(s, 'pPr'),
        isDefault: def === '1' || def === 'true',
      };
      styles.byId[id] = st;
      if (st.type === 'paragraph' && st.isDefault) styles.defaultPara = id;
    }
    // Default paragraph style's run properties count as document defaults.
    const dp = styles.byId[styles.defaultPara];
    if (dp) Object.assign(styles.defaults, dp.rPr);
    return styles;
  }

  /* Walks a style and its basedOn ancestors, nearest first. */
  function styleChain(styles, id) {
    const out = [];
    const seen = new Set();
    let cur = styles.byId[id];
    while (cur && !seen.has(cur.id) && out.length < 12) {
      seen.add(cur.id);
      out.push(cur);
      cur = styles.byId[cur.basedOn];
    }
    return out;
  }

  function paraStyle(ctx, id) {
    const key = id || ctx.styles.defaultPara || '';
    if (ctx.paraCache.has(key)) return ctx.paraCache.get(key);
    const chain = styleChain(ctx.styles, key);
    let tag = null;
    for (const s of chain) { tag = styleTagFor(s.name) || styleTagFor(s.id); if (tag) break; }
    let jc = null, numPr = null, outline = null, indent = null;
    for (const s of chain) {
      if (!jc) jc = val(s.pPr, 'jc');
      const ind = kid(s.pPr, 'ind');
      if (indent == null && ind && (attr(ind, 'left') || attr(ind, 'start'))) indent = +(attr(ind, 'left') || attr(ind, 'start'));
      if (!numPr && kid(s.pPr, 'numPr')) numPr = kid(s.pPr, 'numPr');
      if (outline == null && val(s.pPr, 'outlineLvl') != null) outline = +val(s.pPr, 'outlineLvl');
    }
    // Run formatting from the style, except the document default style and
    // styles that map to Awford's own headings, quotes and code blocks.
    const rPr = {};
    if (!tag || tag === 'subtitle') {
      for (let i = chain.length - 1; i >= 0; i--) {
        if (chain[i].id === ctx.styles.defaultPara) continue;
        Object.assign(rPr, chain[i].rPr);
      }
    }
    const info = { tag, jc, numPr, outline, rPr, indent, name: chain[0] ? chain[0].name : '' };
    ctx.paraCache.set(key, info);
    return info;
  }

  function charStyle(ctx, id) {
    const rPr = {};
    const chain = styleChain(ctx.styles, id);
    for (let i = chain.length - 1; i >= 0; i--) if (chain[i].type === 'character') Object.assign(rPr, chain[i].rPr);
    return rPr;
  }

  function readNumbering(zip, path) {
    const xml = path && parseXML(zip.text(path));
    const abstract = {};
    const nums = {};
    if (!xml) return { level: () => null };
    for (const a of all(xml, 'abstractNum')) {
      const levels = {};
      for (const l of kids(a, 'lvl')) {
        const ind = kid(kid(l, 'pPr'), 'ind');
        const left = ind ? attr(ind, 'left') || attr(ind, 'start') : null;
        levels[attr(l, 'ilvl')] = { fmt: val(l, 'numFmt') || 'decimal', text: val(l, 'lvlText') || '', indent: left != null ? +left : null };
      }
      const link = val(a, 'numStyleLink') || val(a, 'styleLink');
      abstract[attr(a, 'abstractNumId')] = { levels, link };
    }
    for (const n of all(xml, 'num')) nums[attr(n, 'numId')] = val(n, 'abstractNumId');
    return {
      level(numId, ilvl) {
        const a = abstract[nums[numId]];
        if (!a) return null;
        return a.levels[ilvl] || a.levels['0'] || { fmt: 'bullet' };
      },
    };
  }

  const OL_TYPES = { decimal: '', decimalZero: '', lowerLetter: 'lower-alpha', upperLetter: 'upper-alpha', lowerRoman: 'lower-roman', upperRoman: 'upper-roman', ordinal: '', cardinalText: '', ordinalText: '' };

  const JC = { left: 'left', start: 'left', center: 'center', right: 'right', end: 'right', both: 'justify', distribute: 'justify' };

  async function docxToAwford(buffer, opts) {
    const o = opts || {};
    const { zip, mainPath } = openPackage(buffer, 'word');
    const rels = relsOf(zip, mainPath);
    const pathOf = (suffix) => { const r = relOfType(rels, suffix); return r && r.path; };
    const ctx = {
      zip,
      rels,
      theme: { colors: {} },
      notes: new Set(),
      images: [],
      notesList: [],
      noteIndex: new Map(),
      after: [],
      paraCache: new Map(),
      pageBreakAfter: false,
    };
    ctx.theme = readTheme(zip, pathOf('theme'));
    ctx.styles = readStyles(zip, pathOf('styles'), ctx);
    ctx.numbering = readNumbering(zip, pathOf('numbering'));
    ctx.footnotes = readNotes(zip, pathOf('footnotes'), 'footnote');
    ctx.endnotes = readNotes(zip, pathOf('endnotes'), 'endnote');
    if (relOfType(rels, 'comments')) ctx.notes.add('Comments weren’t imported.');
    if (relOfType(rels, 'header') || relOfType(rels, 'footer')) ctx.notes.add('Headers and footers weren’t imported.');

    const doc = parseXML(zip.text(mainPath));
    const body = kid(doc.documentElement, 'body');
    if (!body) throw new ImportProblem('This Word document has no body text.');

    // Page setup from the last section.
    const sect = kid(body, 'sectPr') || all(body, 'sectPr').pop();
    const page = readPage(sect);
    ctx.contentWidthPx = page.contentWidthPx;
    const defaults = ctx.styles.defaults;
    ctx.docFont = defaults.font || ctx.theme.minorFont || null;
    ctx.docSize = defaults.sz || 11;

    let html = blocksToHTML(kids(body), ctx);
    if (ctx.notesList.length) {
      html += '<hr><h4>Notes</h4><ol style="font-size:9pt">' + ctx.notesList.map((n) => '<li>' + n + '</li>').join('') + '</ol>';
    }
    // Pictures: decode, shrink and drop them into their placeholders.
    for (let i = 0; i < ctx.images.length; i++) {
      const img = ctx.images[i];
      let tag = '';
      const ext = (img.path.split('.').pop() || '').toLowerCase();
      const bytes = zip.bytes(img.path);
      if (bytes && IMAGE_TYPES[ext]) {
        let src = 'data:' + IMAGE_TYPES[ext] + ';base64,' + base64(bytes);
        if (o.shrinkImage && ext !== 'svg') {
          const small = await o.shrinkImage(src, 1600);
          if (small) src = small.src;
        }
        const pct = img.widthPx && ctx.contentWidthPx ? Math.max(5, Math.min(100, Math.round((img.widthPx / ctx.contentWidthPx) * 100))) : null;
        tag = `<img src="${src}" alt="${esc(img.alt || '')}"${pct ? ` style="width:${pct}%"` : ''}>`;
      } else if (bytes) {
        ctx.notes.add('Some pictures use formats browsers can’t show (such as .emf), so they were left out.');
      }
      html = html.replace('\u0002IMG' + i + '\u0002', tag);
    }
    return {
      html: html || '<p><br></p>',
      page: page.awford,
      font: ctx.docFont,
      fontSize: ctx.docSize,
      notes: [...ctx.notes],
    };
  }

  function readNotes(zip, path, kind) {
    const map = new Map();
    const xml = path && parseXML(zip.text(path));
    if (!xml) return map;
    for (const n of all(xml, kind)) {
      const type = attr(n, 'type');
      if (type && type !== 'normal') continue;
      map.set(attr(n, 'id'), n);
    }
    return map;
  }

  function readPage(sect) {
    const twip = (v, d) => (v == null || v === '' ? d : +v);
    const sz = kid(sect, 'pgSz'), mar = kid(sect, 'pgMar');
    let w = twip(attr(sz, 'w'), 12240), hgt = twip(attr(sz, 'h'), 15840);
    const landscape = attr(sz, 'orient') === 'landscape' || w > hgt;
    const shortSide = Math.min(w, hgt), longSide = Math.max(w, hgt);
    const near = (a, b) => Math.abs(a - b) < 150;
    let size = 'letter';
    if (near(shortSide, 11906) && near(longSide, 16838)) size = 'a4';
    else if (near(shortSide, 12240) && near(longSide, 20160)) size = 'legal';
    const left = twip(attr(mar, 'left'), 1440), right = twip(attr(mar, 'right'), 1440);
    const options = [['narrow', 720], ['moderate', 1080], ['normal', 1440], ['wide', 2880]];
    const margins = options.reduce((best, cur) => (Math.abs(cur[1] - left) < Math.abs(best[1] - left) ? cur : best))[0];
    const widthTw = (landscape ? longSide : shortSide) - left - right;
    return { awford: { size, orientation: landscape ? 'landscape' : 'portrait', margins }, contentWidthPx: Math.max(200, widthTw / 15) };
  }

  /* Block-level content: paragraphs, lists, tables. */
  function blocksToHTML(elements, ctx) {
    let out = '';
    const stack = []; // open lists: { key, tag }
    const closeTo = (depth) => { while (stack.length > depth) out += '</li></' + stack.pop().tag + '>'; };

    const visit = (els) => {
      for (const el of els) {
        const name = el.localName;
        if (name === 'p') {
          const para = paragraphHTML(el, ctx);
          if (para.list) {
            // Nesting follows how far each item is indented, which is how
            // Word shows "List Bullet 2" styles and multi-level lists.
            const { tag, key, css, indent } = para.list;
            const open = () => { out += `<${tag}${css ? ` style="${css}"` : ''}><li>`; stack.push({ key, tag, indent }); };
            while (stack.length && stack[stack.length - 1].indent > indent + 10) out += '</li></' + stack.pop().tag + '>';
            const top = stack[stack.length - 1];
            if (top && Math.abs(top.indent - indent) <= 10) {
              if (top.key === key) out += '</li><li>';
              else { out += '</li></' + stack.pop().tag + '>'; open(); }
            } else open();
            out += para.inner || '<br>';
          } else {
            closeTo(0);
            if (!(para.pageBreak && para.empty)) out += para.html;
          }
          if (ctx.after.length) { closeTo(0); out += ctx.after.join(''); ctx.after = []; }
          if (para.pageBreak) { closeTo(0); out += '<hr class="wd-pagebreak">'; }
        } else if (name === 'tbl') {
          closeTo(0);
          out += tableHTML(el, ctx);
        } else if (name === 'sdt') {
          visit(kids(kid(el, 'sdtContent')));
        } else if (name === 'customXml' || name === 'ins' || name === 'smartTag') {
          visit(kids(el));
        } else if (name === 'AlternateContent') {
          visit(kids(kid(el, 'Choice') || kid(el, 'Fallback')));
        }
      }
    };
    visit(elements);
    closeTo(0);
    return out;
  }

  function paragraphHTML(p, ctx) {
    const pPr = kid(p, 'pPr');
    const style = paraStyle(ctx, val(pPr, 'pStyle'));
    let tag = style.tag || 'p';
    const outline = val(pPr, 'outlineLvl') != null ? +val(pPr, 'outlineLvl') : style.outline;
    if (tag === 'p' && outline != null && outline < 9) tag = outline === 0 ? 'h2' : outline === 1 ? 'h3' : 'h4';

    const css = [];
    const jc = val(pPr, 'jc') || style.jc;
    if (jc && JC[jc] && JC[jc] !== 'left') css.push('text-align:' + JC[jc]);
    const spacing = kid(pPr, 'spacing');
    if (spacing && attr(spacing, 'line') && (!attr(spacing, 'lineRule') || attr(spacing, 'lineRule') === 'auto')) {
      // Word's "single" spacing is about 1.2 lines in CSS terms.
      const lh = Math.round(((1.2 * +attr(spacing, 'line')) / 240) * 100) / 100;
      if (lh >= 0.9 && lh <= 5 && Math.abs(lh - 1.4) > 0.06) css.push('line-height:' + lh);
    }

    // Lists: direct numbering, or numbering that comes from the style.
    let list = null;
    const numPr = kid(pPr, 'numPr') || style.numPr;
    if (numPr) {
      const numId = val(numPr, 'numId');
      const ilvl = +(val(kid(pPr, 'numPr'), 'ilvl') || val(numPr, 'ilvl') || 0);
      if (numId && numId !== '0') {
        const lvl = ctx.numbering.level(numId, String(ilvl)) || { fmt: 'bullet' };
        // Numbered headings stay headings; "none" levels aren't lists.
        if (lvl.fmt === 'none' || /^h[1-4]$/.test(tag)) return finishParagraph(p, pPr, style, tag, css, null, ctx);
        const ordered = lvl.fmt !== 'bullet' && lvl.fmt !== 'none';
        const t = ordered ? 'ol' : 'ul';
        const typeCss = ordered && OL_TYPES[lvl.fmt] ? 'list-style-type:' + OL_TYPES[lvl.fmt] : '';
        const ind = kid(pPr, 'ind');
        const direct = ind && (attr(ind, 'left') || attr(ind, 'start'));
        const indent = direct != null ? +direct : style.indent != null && !kid(pPr, 'numPr') ? style.indent : lvl.indent != null ? lvl.indent : (ilvl + 1) * 720;
        list = { level: Math.min(ilvl, 8), tag: t, key: t + ':' + (ordered ? numId : '') + ':' + typeCss, css: typeCss, indent };
      }
    }
    return finishParagraph(p, pPr, style, tag, css, list, ctx);
  }

  function finishParagraph(p, pPr, style, tag, css, list, ctx) {
    if (!list) {
      const ind = kid(pPr, 'ind');
      const left = ind && +(attr(ind, 'left') || attr(ind, 'start') || 0);
      if (left > 0 && tag === 'p') css.push('margin-left:' + Math.round(left / 20) + 'pt');
    }

    ctx.pageBreakAfter = false;
    const base = Object.assign({}, style.rPr);
    let inner = inlineHTML(kids(p), ctx, base);
    if (val(kid(pPr, 'rPr'), 'vanish') != null && !inner.replace(/<[^>]+>/g, '').trim()) inner = '';
    const pageBreak = ctx.pageBreakAfter || onOff(pPr, 'pageBreakBefore') === true;

    if (tag === 'subtitle') { tag = 'p'; css.push('font-size:15pt', 'color:#5a6275'); }
    if (tag === 'pre') inner = inner.replace(/<br>/g, '\n');
    const style2 = css.length ? ` style="${css.join(';')}"` : '';
    const html = `<${tag}${style2}>${inner || '<br>'}</${tag}>`;
    return { html, inner: css.length && list ? `<span style="${css.join(';')}">${inner}</span>` : inner, list, pageBreak, empty: !inner };
  }

  /* Inline content: runs, links, fields. Adjacent runs with the same
     formatting are merged to keep the HTML tidy. */
  function inlineHTML(nodes, ctx, base) {
    const segs = [];
    const push = (props, html, raw) => {
      if (!html) return;
      const key = raw ? '\u0000raw' + segs.length : propsKey(props);
      const last = segs[segs.length - 1];
      if (last && last.key === key && !raw) last.html += html;
      else segs.push({ key, props, html, raw });
    };
    const walk = (list) => {
      for (const el of list) {
        switch (el.localName) {
          case 'r': runHTML(el, ctx, base, push); break;
          case 'hyperlink': {
            const rid = attr(el, 'id');
            const rel = rid && ctx.rels[rid];
            let href = rel ? rel.target : null;
            const anchor = attr(el, 'anchor');
            if (!href && anchor) href = '#' + anchor;
            const inner = inlineHTML(kids(el), ctx, base);
            if (href && !/^\s*(javascript|vbscript|data):/i.test(href)) push(null, `<a href="${esc(href)}">${inner}</a>`, true);
            else push(null, inner, true);
            break;
          }
          case 'ins': case 'smartTag': case 'customXml': case 'fldSimple': case 'dir': case 'bdo': case 'moveTo':
            walk(kids(el));
            break;
          case 'sdt': walk(kids(kid(el, 'sdtContent'))); break;
          case 'AlternateContent': walk(kids(kid(el, 'Choice') || kid(el, 'Fallback'))); break;
          case 'del': case 'moveFrom': ctx.notes.add('Tracked changes were accepted.'); break;
          case 'oMath': case 'oMathPara': push({ i: true }, esc(all(el, 't').map((t) => t.textContent).join('')), false); break;
          default: break;
        }
      }
    };
    walk(nodes);
    return segs.map((s) => (s.raw ? s.html : wrap(s.props, s.html, ctx))).join('');
  }

  function propsKey(p) {
    return p ? [p.b, p.i, p.u, p.s, p.va, p.color, p.bg, p.sz, p.font, p.caps, p.smallCaps].map((x) => (x == null ? '' : String(x))).join('|') : '';
  }

  function wrap(p, html, ctx) {
    if (!p) return html;
    const css = [];
    if (p.color && p.color !== '#000000') css.push('color:' + p.color);
    if (p.bg) css.push('background-color:' + p.bg);
    if (p.sz && Math.abs(p.sz - ctx.docSize) > 0.01 && !p.va) css.push('font-size:' + p.sz + 'pt');
    if (p.font && p.font !== ctx.docFont) css.push('font-family:' + fontStack(p.font).replace(/"/g, "'"));
    if (p.caps) css.push('text-transform:uppercase');
    if (p.smallCaps) css.push('font-variant:small-caps');
    let out = html;
    if (css.length) out = `<span style="${css.join(';')}">${out}</span>`;
    if (p.va === 'superscript') out = `<sup>${out}</sup>`;
    if (p.va === 'subscript') out = `<sub>${out}</sub>`;
    if (p.s) out = `<s>${out}</s>`;
    if (p.u) out = `<u>${out}</u>`;
    if (p.i) out = `<i>${out}</i>`;
    if (p.b) out = `<b>${out}</b>`;
    return out;
  }

  function runHTML(r, ctx, base, push) {
    const rPr = kid(r, 'rPr');
    const props = Object.assign({}, base, charStyle(ctx, val(rPr, 'rStyle')), readRunProps(rPr, ctx));
    if (props.vanish) return;
    let html = '';
    const flush = () => { if (html) { push(props, html); html = ''; } };
    for (const c of kids(r)) {
      switch (c.localName) {
        case 't': html += esc(c.textContent).replace(/ {2}/g, '  '); break;
        case 'tab': html += '<span style="white-space:pre">\t</span>'; break;
        case 'br':
          if (attr(c, 'type') === 'page') ctx.pageBreakAfter = true;
          else html += '<br>';
          break;
        case 'cr': html += '<br>'; break;
        case 'noBreakHyphen': html += '‑'; break;
        case 'sym': {
          const code = parseInt(attr(c, 'char') || '', 16);
          if (code && code < 0xf000) html += esc(String.fromCharCode(code));
          break;
        }
        case 'footnoteReference':
        case 'endnoteReference': {
          const map = c.localName === 'footnoteReference' ? ctx.footnotes : ctx.endnotes;
          const id = attr(c, 'id');
          const note = map.get(id);
          if (note) {
            const n = ctx.notesList.length + 1;
            ctx.notesList.push(blocksToHTML(kids(note), ctx)
              .replace(/<\/?p[^>]*>/g, ' ')
              .replace(/<span style="white-space:pre">\t<\/span>/g, ' ')
              .replace(/font-size:[^;"]+;?/g, '')
              .replace(/ style=""/g, '')
              .replace(/\s+/g, ' ')
              .trim());
            flush();
            push(null, `<sup>${n}</sup>`, true);
          }
          break;
        }
        case 'drawing': flush(); drawingHTML(c, ctx, push); break;
        case 'pict': case 'object': {
          flush();
          const img = all(c, 'imagedata')[0];
          const rid = attr(img, 'id');
          if (rid && ctx.rels[rid] && !ctx.rels[rid].external) {
            const i = ctx.images.push({ path: ctx.rels[rid].path, widthPx: null, alt: attr(img, 'title') }) - 1;
            push(null, '\u0002IMG' + i + '\u0002', true);
          }
          for (const tb of all(c, 'txbxContent')) ctx.after.push(blocksToHTML(kids(tb), ctx));
          break;
        }
        case 'AlternateContent': {
          const choice = kid(c, 'Choice') || kid(c, 'Fallback');
          flush();
          for (const d of kids(choice)) {
            if (d.localName === 'drawing') drawingHTML(d, ctx, push);
          }
          break;
        }
        default: break;
      }
    }
    flush();
  }

  function drawingHTML(d, ctx, push) {
    const holder = kid(d, 'inline') || kid(d, 'anchor');
    if (all(d, 'chart').length) ctx.notes.add('Charts weren’t imported.');
    else if (all(d, 'relIds').length) ctx.notes.add('SmartArt diagrams weren’t imported.');
    for (const tb of all(d, 'txbxContent')) ctx.after.push(blocksToHTML(kids(tb), ctx));
    const blip = all(d, 'blip')[0];
    const rid = attr(blip, 'embed');
    const rel = rid && ctx.rels[rid];
    if (!rel) {
      if (attr(blip, 'link')) ctx.notes.add('Linked pictures weren’t imported.');
      return;
    }
    const ext = kid(holder, 'extent');
    const widthPx = ext ? +attr(ext, 'cx') / 9525 : null;
    const docPr = kid(holder, 'docPr');
    const i = ctx.images.push({ path: rel.path, widthPx, alt: attr(docPr, 'descr') || attr(docPr, 'title') || '' }) - 1;
    push(null, '\u0002IMG' + i + '\u0002', true);
  }

  function tableHTML(tbl, ctx) {
    const rows = kids(tbl, 'tr');
    const grid = rows.map((tr) => {
      let col = +(val(kid(tr, 'trPr'), 'gridBefore') || 0);
      const header = onOff(kid(tr, 'trPr'), 'tblHeader') === true;
      const cells = [];
      const collect = (els) => {
        for (const tc of els) {
          if (tc.localName === 'sdt') { collect(kids(kid(tc, 'sdtContent'))); continue; }
          if (tc.localName !== 'tc') continue;
          const tcPr = kid(tc, 'tcPr');
          const span = +(val(tcPr, 'gridSpan') || 1);
          const vm = kid(tcPr, 'vMerge');
          const fill = attr(kid(tcPr, 'shd'), 'fill');
          cells.push({ tc, col, span, header, rowspan: 1, vmerge: vm ? (attr(vm, 'val') === 'restart' ? 'restart' : 'continue') : null, fill: fill && /^[0-9a-f]{6}$/i.test(fill) && fill.toLowerCase() !== 'ffffff' ? '#' + fill : null });
          col += span;
        }
      };
      collect(kids(tr));
      return cells;
    });
    for (let r = 1; r < grid.length; r++) {
      for (const cell of grid[r]) {
        if (cell.vmerge !== 'continue') continue;
        const above = grid[r - 1].find((c) => c.col === cell.col);
        if (!above) continue;
        const origin = above.origin || above;
        origin.rowspan++;
        cell.origin = origin;
        cell.skip = true;
      }
    }
    let out = '<table class="wd-table"><tbody>';
    for (const cells of grid) {
      out += '<tr>';
      for (const c of cells) {
        if (c.skip) continue;
        const tag = c.header ? 'th' : 'td';
        const at = (c.span > 1 ? ` colspan="${c.span}"` : '') + (c.rowspan > 1 ? ` rowspan="${c.rowspan}"` : '') + (c.fill ? ` style="background-color:${c.fill}"` : '');
        // A cell with one plain paragraph doesn't need the <p> around it.
        const inner = blocksToHTML(kids(c.tc).filter((x) => x.localName !== 'tcPr'), ctx)
          .replace(/^<p(?: style="([^"]*)")?>(.*)<\/p>$/s, (m, st, x) => (x.includes('<p') || (st && !/^line-height:[\d.]+$/.test(st)) ? m : x));
        out += `<${tag}${at}>${inner || '<br>'}</${tag}>`;
      }
      out += '</tr>';
    }
    return out + '</tbody></table>';
  }

  /* ================================================================ Excel (.xlsx) */

  const INDEXED = ['000000', 'FFFFFF', 'FF0000', '00FF00', '0000FF', 'FFFF00', 'FF00FF', '00FFFF',
    '000000', 'FFFFFF', 'FF0000', '00FF00', '0000FF', 'FFFF00', 'FF00FF', '00FFFF', '800000', '008000', '000080', '808000',
    '800080', '008080', 'C0C0C0', '808080', '9999FF', '993366', 'FFFFCC', 'CCFFFF', '660066', 'FF8080', '0066CC', 'CCCCFF',
    '000080', 'FF00FF', 'FFFF00', '00FFFF', '800080', '800000', '008080', '0000FF', '00CCFF', 'CCFFFF', 'CCFFCC', 'FFFF99',
    '99CCFF', 'FF99CC', 'CC99FF', 'FFCC99', '3366FF', '33CCCC', '99CC00', 'FFCC00', 'FF9900', 'FF6600', '666699', '969696',
    '003366', '339966', '003300', '333300', '993300', '993366', '333399', '333333'];
  const SHEET_THEME_ORDER = ['lt1', 'dk1', 'lt2', 'dk2', 'accent1', 'accent2', 'accent3', 'accent4', 'accent5', 'accent6', 'hlink', 'folHlink'];

  function xlColor(el, theme) {
    if (!el || attr(el, 'auto') === '1') return null;
    const tint = +(attr(el, 'tint') || 0);
    const rgb = attr(el, 'rgb');
    if (rgb && /^[0-9a-f]{6,8}$/i.test(rgb)) return applyTint(rgb.slice(-6), tint);
    const th = attr(el, 'theme');
    if (th != null) {
      const hex = theme.colors[SHEET_THEME_ORDER[+th]];
      return hex ? applyTint(hex, tint) : null;
    }
    const idx = attr(el, 'indexed');
    if (idx != null && +idx < INDEXED.length) return applyTint(INDEXED[+idx], tint);
    return null;
  }

  const BUILTIN_FORMATS = {
    1: '0', 2: '0.00', 3: '#,##0', 4: '#,##0.00', 5: '"$"#,##0', 6: '"$"#,##0', 7: '"$"#,##0.00', 8: '"$"#,##0.00',
    9: '0%', 10: '0.00%', 11: '0.00E+00', 12: '# ?/?', 13: '# ??/??', 14: 'm/d/yyyy', 15: 'd-mmm-yy', 16: 'd-mmm', 17: 'mmm-yy',
    18: 'h:mm AM/PM', 19: 'h:mm:ss AM/PM', 20: 'h:mm', 21: 'h:mm:ss', 22: 'm/d/yyyy h:mm', 37: '#,##0', 38: '#,##0', 39: '#,##0.00',
    40: '#,##0.00', 41: '#,##0', 42: '"$"#,##0', 43: '#,##0.00', 44: '"$"#,##0.00', 45: 'mm:ss', 46: '[h]:mm:ss', 47: 'mm:ss.0',
    48: '##0.0E+0', 49: '@',
  };

  /* Maps a number-format code to Awfxel's { fmt, dec, sym }. */
  function mapNumberFormat(code) {
    if (!code || /^general$/i.test(code.trim())) return {};
    const section = code.split(';')[0];
    const sym = (/\[\$([^\]-]+)/.exec(section) || /"([$€£¥₹])"/.exec(section) || /([$€£¥₹])/.exec(section) || [])[1];
    const clean = section.replace(/"[^"]*"/g, '').replace(/\[[^\]]*\]/g, '').replace(/\\./g, '').replace(/_./g, '').replace(/\*./g, '');
    if (clean.trim() === '@') return { fmt: 'text' };
    const digits = /[0#?]/.test(clean);
    const hasTime = /[hs]/i.test(clean) || /am\/pm/i.test(clean);
    const hasDate = /[yd]/i.test(clean) || (/m/i.test(clean) && !hasTime);
    if (!digits || /[yd]/i.test(clean)) {
      if (hasDate && hasTime) return { fmt: 'datetime' };
      if (hasDate) return { fmt: 'date' };
      if (hasTime) return { fmt: 'time' };
    }
    if (/E[+-]/i.test(clean)) return {};
    const decMatch = /\.([0#?]+)/.exec(clean);
    const dec = decMatch ? decMatch[1].length : 0;
    if (clean.includes('%')) return { fmt: 'percent', dec };
    if (sym) return { fmt: 'currency', dec, sym: sym.trim() };
    if (clean.includes(',')) return { fmt: 'number', dec };
    if (digits) return { dec };
    return {};
  }

  function readXlStyles(zip, path, theme) {
    const xml = path && parseXML(zip.text(path));
    const out = { xfs: [], defaultSize: 11 };
    if (!xml) return out;
    const formats = {};
    for (const nf of all(xml, 'numFmt')) formats[attr(nf, 'numFmtId')] = attr(nf, 'formatCode');
    const fonts = kids(all(xml, 'fonts')[0], 'font').map((f) => ({
      b: onOff(f, 'b') === true,
      i: onOff(f, 'i') === true,
      u: !!kid(f, 'u') && val(f, 'u') !== 'none',
      st: onOff(f, 'strike') === true,
      sz: val(f, 'sz') ? +val(f, 'sz') : null,
      color: xlColor(kid(f, 'color'), theme),
    }));
    out.defaultSize = (fonts[0] && fonts[0].sz) || 11;
    const fills = kids(all(xml, 'fills')[0], 'fill').map((f) => {
      const pf = kid(f, 'patternFill');
      if (!pf) {
        const stop = all(f, 'stop')[0];
        return stop ? xlColor(kid(stop, 'color'), theme) : null;
      }
      const type = attr(pf, 'patternType');
      if (!type || type === 'none' || type === 'gray125') return null;
      return xlColor(kid(pf, 'fgColor'), theme) || xlColor(kid(pf, 'bgColor'), theme);
    });
    const borders = kids(all(xml, 'borders')[0], 'border').map((b) => {
      const side = (n) => { const s = kid(b, n) || kid(b, n === 'left' ? 'start' : n === 'right' ? 'end' : n); return !!(s && attr(s, 'style') && attr(s, 'style') !== 'none'); };
      return { l: side('left'), r: side('right'), t: side('top'), b: side('bottom') };
    });
    const cellXfs = all(xml, 'cellXfs')[0];
    out.xfs = kids(cellXfs, 'xf').map((xf) => {
      const s = {};
      const font = fonts[+attr(xf, 'fontId') || 0] || {};
      if (font.b) s.b = true;
      if (font.i) s.i = true;
      if (font.u) s.u = true;
      if (font.st) s.st = true;
      if (font.color && font.color !== '#000000') s.color = font.color;
      if (font.sz && font.sz !== out.defaultSize) s.fs = Math.round((13 * font.sz) / out.defaultSize);
      const fill = fills[+attr(xf, 'fillId') || 0];
      if (fill && fill !== '#ffffff') s.bg = fill;
      const bd = borders[+attr(xf, 'borderId') || 0];
      if (bd) {
        if (bd.l && bd.r && bd.t && bd.b) s.border = 'all';
        else if (bd.t && bd.b) s.border = 'outline';
        else if (bd.b) s.border = 'bottom';
        else if (bd.l || bd.r || bd.t) s.border = 'all';
      }
      const al = kid(xf, 'alignment');
      const horiz = attr(al, 'horizontal');
      if (horiz === 'center' || horiz === 'centerContinuous' || horiz === 'distributed') s.align = 'center';
      else if (horiz === 'right') s.align = 'right';
      else if (horiz === 'left' || horiz === 'fill' || horiz === 'justify') s.align = 'left';
      if (attr(al, 'wrapText') === '1' || attr(al, 'wrapText') === 'true') s.wrap = true;
      const id = +(attr(xf, 'numFmtId') || 0);
      const code = formats[id] || BUILTIN_FORMATS[id];
      Object.assign(s, mapNumberFormat(code));
      return s;
    });
    return out;
  }

  function readSharedStrings(zip, path) {
    const xml = path && parseXML(zip.text(path));
    if (!xml) return [];
    return all(xml, 'si').map((si) => {
      const t = kid(si, 't');
      if (t) return t.textContent;
      return kids(si, 'r').map((r) => (kid(r, 't') ? kid(r, 't').textContent : '')).join('');
    });
  }

  // Cells beyond this many grid squares would make the sheet slow to draw.
  // (Awfxel drops its empty padding columns on sheets taller than 2,000 rows.)
  const MAX_GRID_CELLS = 150000;

  function cleanFormula(f) {
    return f.replace(/_xlfn\._xlws\.|_xlfn\.|_xlws\.|_xlpm\./g, '');
  }

  function xlsxToAwfxel(buffer) {
    const { zip, mainPath } = openPackage(buffer, 'excel');
    const rels = relsOf(zip, mainPath);
    const pathOf = (suffix) => { const r = relOfType(rels, suffix); return r && r.path; };
    const wb = parseXML(zip.text(mainPath));
    const theme = readTheme(zip, pathOf('theme'));
    const styles = readXlStyles(zip, pathOf('styles'), theme);
    const strings = readSharedStrings(zip, pathOf('sharedStrings'));
    const date1904 = ['1', 'true'].includes(attr(all(wb, 'workbookPr')[0], 'date1904'));
    const notes = new Set();
    let unsupported = 0;
    // Defined names that stand for a cell, range or constant are written
    // into formulas as plain references, so the formulas stay live.
    const sheetEls = all(wb, 'sheet');
    const globalNames = new Map();
    const localNames = sheetEls.map(() => new Map());
    for (const dn of all(wb, 'definedName')) {
      const nm = (attr(dn, 'name') || '').toUpperCase();
      if (!nm || nm.startsWith('_XLNM.')) continue;
      let text = dn.textContent.trim().replace(/^=/, '');
      let ok = false;
      try {
        const ast = F.parse(text);
        ok = ((ast.type === 'ref' || ast.type === 'range') && ast.sheet) || ast.type === 'num' || ast.type === 'str' || ast.type === 'bool'
          || (ast.type === 'un' && ast.a.type === 'num');
      } catch (e) { ok = false; }
      if (!ok || /#REF!/.test(text)) continue;
      if (/^[-+]/.test(text)) text = '(' + text + ')';
      const local = attr(dn, 'localSheetId');
      if (local != null && localNames[+local]) localNames[+local].set(nm, text);
      else globalNames.set(nm, text);
    }

    const sheets = [];
    let sheetIndex = -1;
    for (const sh of sheetEls) {
      sheetIndex++;
      const scoped = localNames[sheetIndex];
      const lookup = (n) => scoped.get(n) || globalNames.get(n) || null;
      const prepare = (f) => {
        const cleaned = cleanFormula(f);
        return globalNames.size || scoped.size ? F.replaceNames(cleaned, lookup) : cleaned;
      };
      const name = attr(sh, 'name') || 'Sheet' + (sheets.length + 1);
      const rel = rels[attr(sh, 'id')];
      if (!rel || !zip.has(rel.path)) continue;
      const ws = parseXML(zip.text(rel.path));
      if (!ws || !kid(ws.documentElement, 'sheetData')) {
        notes.add('Chart sheets weren’t imported.');
        continue;
      }
      const sheetRels = relsOf(zip, rel.path);
      if (relOfType(sheetRels, 'drawing')) notes.add('Charts and pictures weren’t imported.');
      if (relOfType(sheetRels, 'comments')) notes.add('Comments weren’t imported.');
      if (relOfType(sheetRels, 'table')) notes.add('Excel tables were imported as plain cells.');
      if (all(ws, 'mergeCell').length) notes.add('Merged cells were split; their text stays in the top-left cell.');

      const cells = {};
      const shared = {};
      let maxR = 0, maxC = 0;
      let rowIdx = 0;
      for (const row of kids(kid(ws.documentElement, 'sheetData'), 'row')) {
        rowIdx = attr(row, 'r') ? +attr(row, 'r') - 1 : rowIdx;
        let colIdx = 0;
        for (const c of kids(row, 'c')) {
          const ref = attr(c, 'r');
          const pos = ref ? F.parseCellName(ref) : { r: rowIdx, c: colIdx };
          if (!pos) continue;
          colIdx = pos.c + 1;
          const t = attr(c, 't') || 'n';
          const style = styles.xfs[+(attr(c, 's') || 0)] || {};
          const vEl = kid(c, 'v');
          const v = vEl ? vEl.textContent : null;
          const fEl = kid(c, 'f');

          // The cached value, as Awfxel would type it.
          let literal = null;
          let isDateText = false;
          if (t === 's') literal = strings[+v] != null ? strings[+v] : null;
          else if (t === 'inlineStr') literal = all(kid(c, 'is'), 't').map((x) => x.textContent).join('');
          else if (t === 'str') literal = v;
          else if (t === 'b') literal = v === '1' ? 'TRUE' : v === '0' ? 'FALSE' : null;
          else if (t === 'e') literal = v;
          else if (t === 'd' && v) {
            const d = new Date(v);
            if (!isNaN(d)) { literal = String((Date.UTC(d.getFullYear(), d.getMonth(), d.getDate()) - Date.UTC(1899, 11, 30)) / 86400000); isDateText = true; }
          } else if (v != null && v !== '') {
            literal = v;
            if (date1904 && (style.fmt === 'date' || style.fmt === 'datetime')) literal = String(+v + 1462);
          }
          if (literal != null && (t === 's' || t === 'inlineStr' || t === 'str')) {
            const parsed = F.parseLiteral(literal);
            if (typeof parsed !== 'string' || parsed !== literal || literal[0] === '=' || literal[0] === "'") literal = "'" + literal;
          }

          // Formulas, including shared ones that only the first cell spells out.
          let raw = literal;
          if (fEl) {
            let formula = null;
            const si = attr(fEl, 'si');
            const text = fEl.textContent;
            if (attr(fEl, 't') === 'shared' && si != null) {
              if (text) { shared[si] = { f: prepare(text), r: pos.r, c: pos.c }; formula = shared[si].f; }
              else if (shared[si]) formula = F.shiftFormula('=' + shared[si].f, pos.r - shared[si].r, pos.c - shared[si].c).slice(1);
            } else if (text) formula = prepare(text);
            if (formula) {
              if (!F.unsupported(formula)) raw = '=' + formula;
              else unsupported++;
            }
          }

          const cell = {};
          if (raw != null && raw !== '') cell.v = raw;
          const st = Object.assign({}, style);
          if (isDateText && !st.fmt) st.fmt = 'date';
          if (Object.keys(st).length) cell.s = st;
          if (cell.v == null && !cell.s) continue;
          cells[F.cellName(pos.c, pos.r)] = cell;
          if (cell.v != null || cell.s.bg || cell.s.border) {
            if (pos.r > maxR) maxR = pos.r;
            if (pos.c > maxC) maxC = pos.c;
          }
        }
        rowIdx++;
      }

      // Column widths: Excel counts characters of its default font. Awfxel's
      // interface font is a little wider, so each character gets 8px.
      const colW = {};
      const charPx = (w) => Math.max(24, Math.round(w * 8 + 5));
      const fmt = all(ws, 'sheetFormatPr')[0];
      const baseW = attr(fmt, 'defaultColWidth') ? charPx(+attr(fmt, 'defaultColWidth')) : charPx(8.43);
      for (let c = 0; c <= Math.max(maxC, 0); c++) colW[c] = baseW;
      for (const col of all(ws, 'col')) {
        const lo = +attr(col, 'min') - 1, hi = Math.min(+attr(col, 'max') - 1, maxC + 5);
        const hidden = attr(col, 'hidden') === '1' || attr(col, 'hidden') === 'true';
        const w = attr(col, 'width') ? charPx(+attr(col, 'width')) : baseW;
        for (let c = lo; c <= hi; c++) colW[c] = hidden ? 24 : w;
      }

      // Drop formatting-only cells outside the area that holds content.
      for (const k of Object.keys(cells)) {
        const p = F.parseCellName(k);
        if (p.r > maxR || p.c > maxC) delete cells[k];
      }
      // Keep very large sheets usable.
      const gridCols = maxR > 2000 ? Math.max(8, maxC + 3) : Math.max(26, maxC + 2);
      const maxRows = Math.max(2000, Math.floor(MAX_GRID_CELLS / (gridCols + 1)) - 20);
      if (maxR >= maxRows) {
        for (const k of Object.keys(cells)) if (F.parseCellName(k).r >= maxRows) delete cells[k];
        notes.add(`“${name}” was cut to its first ${maxRows.toLocaleString()} rows so it stays fast to edit.`);
      }
      sheets.push({ name: name.slice(0, 31), cells, colW, charts: [], hidden: attr(sh, 'state') === 'hidden' || attr(sh, 'state') === 'veryHidden' });
    }
    if (!sheets.length) throw new ImportProblem('This workbook has no sheets Awfxel can open.');
    if (unsupported) notes.add(`${unsupported} ${unsupported === 1 ? 'formula uses' : 'formulas use'} features Awfxel doesn’t have yet, so ${unsupported === 1 ? 'it keeps its' : 'they keep their'} last saved ${unsupported === 1 ? 'value' : 'values'}.`);
    let active = +(attr(all(wb, 'workbookView')[0], 'activeTab') || 0);
    if (!sheets[active]) active = 0;
    return { book: { format: 'awfxel', version: 1, sheets, active, view: { gridlines: true, formulas: false } }, notes: [...notes] };
  }

  window.AwfOOXML = { docxToAwford, xlsxToAwfxel, ImportProblem, mapNumberFormat, applyTint };
})();
