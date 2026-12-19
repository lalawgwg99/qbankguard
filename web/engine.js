// qbankguard web engine — browser port of the Python core (src/qbankguard/core.py).
// Runs entirely locally: no question data ever leaves the device.
// Differences vs CLI: near-duplicate candidate generation is a simpler
// inverted index (fine for browser-sized banks), no Moodle/Anki import,
// no version diff, no clusters. Exact/shuffle/conflict/variant/flip
// rules match the CLI.
(function (root) {
  "use strict";

  var NEGATION_MARKERS = [
    "incorrect", "incorrectly", "not correct", "not true", "untrue",
    "false", "except", "least likely", "least", "never", "which is not",
    "does not", "doesn't", "is not", "isn't", "are not", "aren't",
    "cannot", "can't", "wrong", "not an example", "not a valid",
    "not valid", "invalid", "fails to", "fail to", "avoid",
    "prohibited", "forbidden", "not appropriate", "inappropriate",
    "no longer", "not part of", "does not belong", "not belong",
    "which of the following is not", "all of the following except",
    "錯誤", "不正確", "何者非", "何者不是", "何者為非", "下列何者錯誤",
    "下列何者不", "哪一個不是", "哪一項不", "哪一個不", "不屬於",
    "不包括", "除外", "最不", "不應", "不可", "禁止", "避免",
    "不適當", "不恰當", "無效", "不成立", "不符合", "錯誤的",
    "不正确", "错误", "不属于", "不适当", "无效"
  ];

  function normalizeText(text) {
    var t = String(text == null ? "" : text).normalize("NFKC").toLowerCase();
    t = t.replace(/[^\p{L}\p{N}_]+/gu, " ");
    return t.replace(/\s+/g, " ").trim();
  }

  function normalizeOption(text) {
    var raw = String(text == null ? "" : text);
    raw = raw.replace(/^\s*[\(\[]?\s*[A-Ha-hＡ-Ｈ]\s*[\)\]\.、:：]\s*/, "");
    return normalizeText(raw);
  }

  function maskNumbers(normalized) {
    var nums = [];
    var masked = normalized.replace(/\d+(?:\.\d+)?/g, function (m) {
      nums.push(m); return "#";
    });
    return { masked: masked, numbers: nums };
  }

  function negationMarkers(stem) {
    var low = String(stem).normalize("NFKC").toLowerCase();
    return NEGATION_MARKERS.filter(function (m) { return low.indexOf(m) !== -1; });
  }

  function fromDict(d, index) {
    if (!d || typeof d !== "object") throw new Error("question #" + index + ": expected an object");
    var stem = d.stem != null ? d.stem : (d.question != null ? d.question : d.text);
    if (stem == null || String(stem).trim() === "")
      throw new Error("question #" + index + ": missing 'stem' (question text)");
    var opts = d.options != null ? d.options : (d.choices || []);
    if (opts && !Array.isArray(opts) && typeof opts === "object")
      opts = Object.keys(opts).sort().map(function (k) { return opts[k]; });
    if (!Array.isArray(opts)) throw new Error("question #" + index + ": 'options' must be a list");
    return {
      id: String(d.id != null ? d.id : index),
      stem: String(stem),
      options: opts.map(String),
      answer: d.answer != null ? d.answer : (d.answer_index != null ? d.answer_index : d.correct),
      image_hash: d.image_hash ? String(d.image_hash) : null
    };
  }

  function answerIndex(q, normOpts) {
    var a = q.answer;
    if (a == null || typeof a === "boolean") return -1;
    if (typeof a === "number" && Number.isInteger(a))
      return a >= 0 && a < normOpts.length ? a : -1;
    var s = String(a).trim();
    if (s.length === 1 && "ABCDEFGH".indexOf(s.toUpperCase()) !== -1) {
      var i = s.toUpperCase().charCodeAt(0) - 65;
      return i < normOpts.length ? i : -1;
    }
    if (/^\d+$/.test(s)) {
      var k = parseInt(s, 10);
      return k < normOpts.length ? k : -1;
    }
    return normOpts.indexOf(normalizeOption(s));
  }

  function shingles(normalized) {
    var words = normalized.split(" ").filter(Boolean);
    var out = new Set();
    if (words.length >= 8) {
      words.forEach(function (w) { out.add(w); });
      for (var i = 0; i + 1 < words.length; i++) out.add(words[i] + " " + words[i + 1]);
      return out;
    }
    var t = normalized.replace(/ /g, "");
    if (t.length < 3) { if (t) out.add(t); return out; }
    for (var j = 0; j + 3 <= t.length; j++) out.add(t.slice(j, j + 3));
    return out;
  }

  function jaccard(a, b) {
    if (!a.size && !b.size) return 1;
    if (!a.size || !b.size) return 0;
    var inter = 0;
    a.forEach(function (x) { if (b.has(x)) inter++; });
    return inter / (a.size + b.size - inter);
  }

  function effectiveThreshold(len) {
    if (len < 12) return 0.90;
    if (len < 20) return 0.82;
    if (len < 30) return 0.75;
    return 0.70;
  }

  function scanQuestions(rawQuestions) {
    var qs = rawQuestions.map(fromDict);
    var n = qs.length, findings = [], handled = new Set();
    function pk(i, j) { return i < j ? i + "," + j : j + "," + i; }

    var normStems = [], normOpts = [], answers = [], stemLens = [];
    var groups = new Map(), maskedGroups = new Map();
    var stemNums = [], optNums = [], maskedOptSets = [];

    qs.forEach(function (q, idx) {
      var stem = normalizeText(q.stem);
      var opts = q.options.map(normalizeOption);
      normStems.push(stem); normOpts.push(opts);
      var canonical = stem + "\x00" + opts.slice().sort().join("\x00");
      if (!groups.has(canonical)) groups.set(canonical, []);
      groups.get(canonical).push(idx);

      var ms = maskNumbers(stem); stemNums.push(ms.numbers);
      var maskedOpts = [], onums = [];
      opts.forEach(function (opt) {
        var m = maskNumbers(opt), masked = m.masked;
        if (m.numbers.length)
          masked = masked.split(" ").map(function (w) {
            return w.length > 3 && w.endsWith("s") && /^[a-z]+$/.test(w) ? w.slice(0, -1) : w;
          }).join(" ");
        maskedOpts.push(masked); onums = onums.concat(m.numbers);
      });
      optNums.push(onums);
      maskedOptSets.push(new Set(maskedOpts));
      if (ms.numbers.length || onums.length) {
        var mk = ms.masked + "\x00" + maskedOpts.slice().sort().join("\x00");
        if (!maskedGroups.has(mk)) maskedGroups.set(mk, []);
        maskedGroups.get(mk).push(idx);
      }
      var ai = answerIndex(q, opts);
      answers.push(ai >= 0 ? opts[ai] : null);
      stemLens.push(stem.replace(/ /g, "").length);
    });

    // 1. Canonical groups: exact / shuffle / answer conflict
    groups.forEach(function (idxs) {
      if (idxs.length < 2) return;
      var groupAnswers = new Set(idxs.map(function (i) { return answers[i]; }).filter(Boolean));
      var ordered = new Set(idxs.map(function (i) {
        return normStems[i] + "\x00" + normOpts[i].join("\x00");
      }));
      var ids = idxs.map(function (i) { return qs[i].id; });
      for (var x = 0; x < idxs.length; x++)
        for (var y = x + 1; y < idxs.length; y++) handled.add(pk(idxs[x], idxs[y]));
      if (groupAnswers.size > 1) {
        findings.push({ type: "answer_conflict", question_ids: ids, similarity: 1,
          severity: "critical", recommendation: "review",
          evidence: { diff: "identical stem and option set, but correct option content differs",
            answer_contents: Array.from(groupAnswers).sort(),
            answer_letters: idxs.map(function (i) { return String(qs[i].answer); }) } });
      } else if (ordered.size === 1) {
        findings.push({ type: "exact_duplicate", question_ids: ids, similarity: 1,
          severity: "medium", recommendation: "merge",
          evidence: { diff: "stem, option order and answer are identical" } });
      } else {
        findings.push({ type: "shuffle_duplicate", question_ids: ids, similarity: 1,
          severity: "medium", recommendation: "merge",
          evidence: { diff: "same stem and option set, options reordered; answer letter moved but answer content is the same",
            answer_content: groupAnswers.size ? Array.from(groupAnswers)[0] : null,
            answer_letters: idxs.map(function (i) { return String(qs[i].answer); }) } });
      }
    });

    // 2. Numeric variants
    maskedGroups.forEach(function (idxs) {
      if (idxs.length < 2) return;
      var numberSets = new Set(idxs.map(function (i) {
        return stemNums[i].join(",") + "|" + optNums[i].join(",");
      }));
      if (numberSets.size < 2) return;
      var fresh = idxs.filter(function (i) {
        return idxs.some(function (j) { return j !== i && !handled.has(pk(i, j)); });
      });
      if (fresh.length < 2) return;
      for (var x = 0; x < fresh.length; x++)
        for (var y = x + 1; y < fresh.length; y++) handled.add(pk(fresh[x], fresh[y]));
      var numbers = {};
      fresh.forEach(function (i) {
        numbers[qs[i].id] = { stem: stemNums[i], options: optNums[i] };
      });
      findings.push({ type: "numeric_variant",
        question_ids: fresh.map(function (i) { return qs[i].id; }),
        similarity: 1, severity: "info", recommendation: "keep",
        evidence: { diff: "identical except for numbers (stem and/or options); legitimate parameter variants, do not delete as duplicates",
          numbers: numbers } });
    });

    // 3. Near duplicates + negation flips (simple inverted index)
    var shingleSets = normStems.map(shingles);
    var index = new Map();
    shingleSets.forEach(function (s, i) {
      s.forEach(function (h) {
        if (!index.has(h)) index.set(h, []);
        index.get(h).push(i);
      });
    });
    var pairHits = new Map();
    index.forEach(function (idxs) {
      if (idxs.length < 2 || idxs.length > 100) return;
      for (var x = 0; x < idxs.length; x++)
        for (var y = x + 1; y < idxs.length; y++) {
          var a = idxs[x], b = idxs[y];
          var la = shingleSets[a].size, lb = shingleSets[b].size;
          if (!la || !lb || Math.min(la, lb) / Math.max(la, lb) < 0.70) continue;
          var k = pk(a, b);
          pairHits.set(k, (pairHits.get(k) || 0) + 1);
        }
    });

    pairHits.forEach(function (hits, key) {
      if (handled.has(key)) return;
      var parts = key.split(","), i = +parts[0], j = +parts[1];
      var sim = jaccard(shingleSets[i], shingleSets[j]);
      var negI = negationMarkers(qs[i].stem), negJ = negationMarkers(qs[j].stem);
      var flipped = (negI.length > 0) !== (negJ.length > 0);
      var optSim = jaccard(new Set(normOpts[i]), new Set(normOpts[j]));
      if (sim < 0.70 && !(flipped && sim >= 0.45 && optSim >= 0.75)) return;
      var combined = 0.75 * sim + 0.25 * optSim;
      var eff = effectiveThreshold(Math.min(stemLens[i], stemLens[j]));
      if (!flipped && eff > 0.70 && combined < eff) return;
      handled.add(key);
      if (flipped) {
        var markers = {}; markers[qs[i].id] = negI; markers[qs[j].id] = negJ;
        findings.push({ type: "negation_flip", question_ids: [qs[i].id, qs[j].id],
          similarity: sim, severity: "high", recommendation: "review",
          evidence: { diff: "near-identical stems but polarity differs (one asks for the correct option, the other for the incorrect one); answer logic is inverted -- never auto-delete as a duplicate",
            negation_markers: markers,
            answer_contents: [answers[i], answers[j]],
            option_similarity: Math.round(optSim * 10000) / 10000 } });
        return;
      }
      var mi = maskNumbers(normStems[i]), mj = maskNumbers(normStems[j]);
      var maskedEqual = mi.masked === mj.masked &&
        maskedOptSets[i].size === maskedOptSets[j].size &&
        Array.from(maskedOptSets[i]).every(function (v) { return maskedOptSets[j].has(v); });
      if (maskedEqual && (mi.numbers.join() !== mj.numbers.join() ||
          optNums[i].join() !== optNums[j].join())) {
        var nums = {};
        nums[qs[i].id] = { stem: mi.numbers, options: optNums[i] };
        nums[qs[j].id] = { stem: mj.numbers, options: optNums[j] };
        findings.push({ type: "numeric_variant", question_ids: [qs[i].id, qs[j].id],
          similarity: sim, severity: "info", recommendation: "keep",
          evidence: { diff: "identical except for numbers", numbers: nums } });
        return;
      }
      var conflict = answers[i] && answers[j] && answers[i] !== answers[j];
      findings.push({ type: "near_duplicate", question_ids: [qs[i].id, qs[j].id],
        similarity: sim, severity: conflict ? "high" : "medium",
        recommendation: conflict ? "review" : "merge",
        evidence: { diff: "stem shingle Jaccard above threshold",
          answer_contents: [answers[i], answers[j]],
          answer_conflict: !!conflict,
          option_similarity: Math.round(optSim * 10000) / 10000 } });
    });

    // 4. Image duplicates
    var byImage = new Map();
    qs.forEach(function (q, i) {
      if (!q.image_hash) return;
      if (!byImage.has(q.image_hash)) byImage.set(q.image_hash, []);
      byImage.get(q.image_hash).push(i);
    });
    byImage.forEach(function (idxs, h) {
      if (idxs.length < 2) return;
      findings.push({ type: "image_duplicate",
        question_ids: idxs.map(function (i) { return qs[i].id; }),
        similarity: 1, severity: "low", recommendation: "review",
        evidence: { diff: "identical image hash; check whether the questions are truly the same or reuse a figure",
          image_hash: h } });
    });

    var order = { critical: 0, high: 1, medium: 2, low: 3, info: 4 };
    findings.sort(function (a, b) {
      return order[a.severity] - order[b.severity] ||
        (a.type < b.type ? -1 : a.type > b.type ? 1 : 0);
    });
    return { total_questions: n, findings: findings, questions: qs };
  }

  // ---- Input parsing: JSON / CSV ----
  function parseBank(text) {
    var trimmed = String(text).trim();
    if (!trimmed) throw new Error("Nothing to scan yet — paste or upload a question bank, or try the example.");
    if (trimmed[0] === "{" || trimmed[0] === "[") {
      var data = JSON.parse(trimmed);
      var list = Array.isArray(data) ? data : data.questions;
      if (!Array.isArray(list)) throw new Error("JSON must be a list of questions, or an object with a 'questions' list.");
      return list;
    }
    return parseCsv(trimmed);
  }

  function parseCsv(text) {
    var rows = [], row = [], cell = "", inQuotes = false;
    for (var i = 0; i < text.length; i++) {
      var c = text[i];
      if (inQuotes) {
        if (c === '"') {
          if (text[i + 1] === '"') { cell += '"'; i++; } else inQuotes = false;
        } else cell += c;
      } else if (c === '"') inQuotes = true;
      else if (c === ",") { row.push(cell); cell = ""; }
      else if (c === "\n" || c === "\r") {
        if (c === "\r" && text[i + 1] === "\n") i++;
        row.push(cell); cell = "";
        if (row.some(function (v) { return v.trim() !== ""; })) rows.push(row);
        row = [];
      } else cell += c;
    }
    row.push(cell);
    if (row.some(function (v) { return v.trim() !== ""; })) rows.push(row);
    if (rows.length < 2) throw new Error("CSV needs a header row plus at least one question row.");

    var headers = rows[0].map(function (h) { return h.trim().toLowerCase(); });
    var aliases = {
      id: ["id", "qid", "編號"], stem: ["stem", "question", "text", "題目", "題幹"],
      answer: ["answer", "correct", "answer_index", "答案", "正解"],
      image_hash: ["image_hash", "image", "圖片"]
    };
    var col = {}, optionCols = [];
    headers.forEach(function (h, pos) {
      Object.keys(aliases).forEach(function (k) {
        if (aliases[k].indexOf(h) !== -1 && col[k] == null) col[k] = pos;
      });
      var m = h.match(/^(?:option|choice|opt|選項)\s*[_ ]?([a-h1-8])$/) || h.match(/^([a-h])$/);
      if (m) optionCols.push({ pos: pos, key: m[1] });
    });
    if (col.stem == null)
      throw new Error("CSV header needs a 'stem' (or 'question') column. Found: " + rows[0].join(", "));
    optionCols.sort(function (a, b) { return a.key < b.key ? -1 : 1; });

    return rows.slice(1).map(function (r, i) {
      var q = { id: col.id != null && r[col.id] ? r[col.id].trim() : String(i),
        stem: (r[col.stem] || "").trim(),
        options: optionCols.map(function (o) { return (r[o.pos] || "").trim(); })
          .filter(function (v) { return v !== ""; }) };
      if (col.answer != null) q.answer = (r[col.answer] || "").trim();
      if (col.image_hash != null && r[col.image_hash]) q.image_hash = r[col.image_hash].trim();
      return q;
    }).filter(function (q) { return q.stem !== ""; });
  }

  var api = { scanQuestions: scanQuestions, parseBank: parseBank,
    normalizeText: normalizeText, negationMarkers: negationMarkers };
  if (typeof module !== "undefined" && module.exports) module.exports = api;
  root.QBankGuard = api;
})(typeof window !== "undefined" ? window : globalThis);
