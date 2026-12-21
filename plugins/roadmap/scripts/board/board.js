// Roadmap board client. Vanilla JS, no build, no network beyond this board's own origin.
// Every piece of data is rendered with textContent / createElement, never as HTML.
"use strict";

// "Save a copy": one HTML file that opens from disk without the board. A pure function of the board's own page
// (index.html), its stylesheet and script as the board serves them, and the data to show, so a test runs it
// outside a browser. The data sits in a JSON script element whose text holds no "<", ">" or "&" (each is a \u
// escape inside a JSON string, read back unchanged by JSON.parse): no text can end that element or start markup.
// This file holds no closing tag of its own element either, since the copy carries it inline. "" when the page,
// the stylesheet or the script does not have the expected shape: the caller then saves nothing.
function boardCopyHtml(indexHtml, css, js, data) {
  const SCRIPT = "scr" + "ipt";
  const styleTag = '<link rel="stylesheet" href="/board.css">';
  const scriptTag = "<" + SCRIPT + ' src="/board.js"></' + SCRIPT + ">";
  const once = (text, marker) => text.indexOf(marker) >= 0 && text.indexOf(marker) === text.lastIndexOf(marker);
  if (!once(indexHtml, styleTag) || !once(indexHtml, scriptTag)) return "";
  if (new RegExp("</style", "i").test(css) || new RegExp("<(?:/?" + SCRIPT + "|!--)", "i").test(js)) return "";
  const json = JSON.stringify(data).replace(/[<>&\u2028\u2029]/g,
    (c) => "\\u" + ("000" + c.charCodeAt(0).toString(16)).slice(-4));
  // spliced by position, never String.replace: "$&" in the text must stay as it is
  const splice = (text, marker, by) => {
    const at = text.indexOf(marker);
    return text.slice(0, at) + by + text.slice(at + marker.length);
  };
  const withStyle = splice(indexHtml, styleTag, "<style>\n" + css + "</style>");
  return splice(withStyle, scriptTag,
    "<" + SCRIPT + ' type="application/json" id="board-copy">' + json + "</" + SCRIPT + ">\n"
    + "<" + SCRIPT + ">\n" + js + "</" + SCRIPT + ">");
}

if (typeof module === "object" && module.exports) module.exports = { boardCopyHtml };

(function () {
  if (typeof document === "undefined") return;  // loaded by a test, for boardCopyHtml only
  const $ = (id) => document.getElementById(id);
  const tabs = $("tabs");
  const strip = $("strip");
  const errorLine = $("error");
  const banner = $("banner");
  const layout = $("layout");
  const board = $("board");
  const links = $("links");
  const drawer = $("drawer");
  const running = $("running");
  const parkedLine = $("parked");
  const conn = $("conn");
  const SVG_NS = links.namespaceURI;
  // a saved copy carries its data here and never asks the board for anything
  const copyData = $("board-copy");

  const POLL_MS = 5000;
  const RETRY_STREAM_MS = 30000;
  const STALL_MS = 30000;  // no tick for this long: the board has stopped updating
  const SLOW_READ_S = 120;  // ticks arrive but the last read is older than this: the board is slow, not stopped

  let payload = null;
  const ui = { key: null, open: null, hover: null };

  // ------------------------------------------------------------------ helpers

  function el(tag, cls, text) {
    const node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text !== undefined && text !== null && text !== "") node.textContent = String(text);
    return node;
  }

  function add(parent, ...children) {
    for (const child of children) {
      if (child === null || child === undefined || child === false) continue;
      parent.appendChild(typeof child === "string" ? document.createTextNode(child) : child);
    }
    return parent;
  }

  function clear(node) {
    while (node.firstChild) node.removeChild(node.firstChild);
  }

  function richInto(parent, text) {
    // a closing message's markdown, as text nodes: **bold** and `code`, nothing else is read
    const re = /\*\*(.+?)\*\*|`([^`]+)`/g;
    let at = 0;
    let m;
    while ((m = re.exec(text)) !== null) {
      if (m.index > at) parent.appendChild(document.createTextNode(text.slice(at, m.index)));
      if (m[1] !== undefined) parent.appendChild(richInto(el("strong"), m[1]));
      else parent.appendChild(el("span", "mono", m[2]));
      at = re.lastIndex;
    }
    if (at < text.length) parent.appendChild(document.createTextNode(text.slice(at)));
    return parent;
  }

  function rich(tag, cls, text) {
    return richInto(el(tag, cls), String(text || ""));
  }

  function richBlock(text) {
    // a multi-line message: one line each, a blank line as a gap
    const box = el("div", "msg");
    for (const line of String(text || "").split("\n")) box.appendChild(line.trim() ? rich("div", "", line) : el("div", "gap"));
    return box;
  }

  function safeLink(url, text) {
    // only absolute http(s) URLs become links; a path or anything else stays plain text. The URL is
    // never resolved against this board's own address, which serves no file.
    let parsed = null;
    try {
      parsed = new URL(url);
    } catch (err) {
      parsed = null;
    }
    if (!parsed || (parsed.protocol !== "http:" && parsed.protocol !== "https:")) return el("span", "", text || url);
    const a = el("a", "", text || url);
    a.href = parsed.href;
    a.target = "_blank";
    a.rel = "noopener noreferrer";
    return a;
  }

  function fallbackCopy(text) {
    const area = document.createElement("textarea");
    area.value = text;
    area.setAttribute("readonly", "");
    area.style.position = "fixed";
    area.style.opacity = "0";
    document.body.appendChild(area);
    area.select();
    let ok = false;
    try {
      ok = document.execCommand("copy");
    } catch (err) {
      ok = false;
    }
    document.body.removeChild(area);
    return ok;
  }

  function copyButton(text, label) {
    // navigator.clipboard where the browser allows it, else a hidden textarea and execCommand
    const button = el("button", "copy", label || "copy");
    button.type = "button";
    button.title = "Copy " + text;
    const done = (ok) => {
      button.textContent = ok ? "copied" : "copy failed";
      window.setTimeout(() => { button.textContent = label || "copy"; }, 1500);
    };
    button.addEventListener("click", (event) => {
      event.stopPropagation();
      if (navigator.clipboard && navigator.clipboard.writeText) {
        navigator.clipboard.writeText(text).then(() => done(true), () => done(fallbackCopy(text)));
      } else {
        done(fallbackCopy(text));
      }
    });
    return button;
  }

  function lookKind(value) {
    // a URL stays a link; an absolute path (or a home-relative one) gets a copy button; anything else is a sentence
    if (/^https?:\/\//i.test(value)) return "url";
    if (/^(?:[A-Za-z]:[\\/]|\/|\\\\|~)/.test(value)) return "path";
    return "text";
  }

  function lookAt(value, compact) {
    const kind = lookKind(value);
    if (kind === "url") return safeLink(value, compact ? "look at" : value);
    if (kind === "path") {
      const box = el("span", "look");
      if (!compact) box.appendChild(el("span", "mono path", value));
      box.appendChild(copyButton(value, compact ? "copy path to look at" : "copy"));
      return box;
    }
    return compact ? null : el("span", "dim", value);
  }

  function dotClass(status) {
    if (status === "merged") return "ok";
    if (status === "building") return "on";
    if (status === "pr-open") return "pr";
    return "no";
  }

  function logParts(line) {
    // "- 2025-01-15 09:30 text" -> ["09:30", "text"]
    const m = /^-?\s*(?:\d{4}-\d{2}-\d{2}\s+)?(\d{1,2}:\d{2})\s+(.*)$/.exec(line);
    return m ? [m[1], m[2]] : ["", line.replace(/^-\s*/, "")];
  }

  function isoTime(iso, withSeconds) {
    // "2026-11-28T12:04:05" -> "12:04:05" (or "12:04"); "" for anything else
    const m = /T(\d{2}:\d{2})(:\d{2})?/.exec(String(iso || ""));
    return m ? m[1] + (withSeconds && m[2] ? m[2] : "") : "";
  }

  function currentView() {
    if (!payload || !payload.roadmaps || payload.roadmaps.length === 0) return null;
    const views = payload.roadmaps;
    return views.find((v) => v.key === ui.key) || views[0];
  }

  function allCards(view) {
    const cards = [];
    for (const col of view.columns) for (const card of col.cards) cards.push(card);
    return cards;
  }

  function findCard(view, id) {
    return view ? allCards(view).find((c) => c.id === id) || null : null;
  }

  function cardNode(id) {
    return board.querySelector('[data-id="' + CSS.escape(id) + '"]');
  }

  function linkedIds(card) {
    // up: what the card needs (its dependencies); down: what it feeds (its dependents, or a
    // gate's held slices). Each entry is {id, status}.
    if (!card || card.kind === "close") return { up: [], down: [] };
    if (card.kind === "gate") return { up: [], down: card.blocks.map((id) => ({ id: id, status: "" })) };
    return {
      up: card.deps_up.map((d) => ({ id: d.id, status: d.status })),
      down: card.deps_down.map((d) => ({ id: d.id, status: d.status })),
    };
  }

  // ------------------------------------------------------------------ tabs and strip

  function renderTabs(views, view) {
    clear(tabs);
    tabs.hidden = views.length < 2;
    if (views.length < 2) return;
    for (const v of views) {
      const a = el("a", (v.key === view.key ? "on" : "") + (v.error ? " err" : ""), v.slug);
      a.href = "#" + encodeURIComponent(v.key);
      a.title = v.key;
      tabs.appendChild(a);
    }
  }

  function stripItem(label, value, cls) {
    const box = el("div", cls || "");
    add(box, el("div", "k", label));
    const v = el("div", "v");
    if (value instanceof Node) v.appendChild(value);
    else v.textContent = String(value);
    box.appendChild(v);
    return box;
  }

  function attentionText(view) {
    const att = view.attention || {};
    const parts = [];
    const yoursNow = (view.gates_ready || []).length;
    if (yoursNow) parts.push(yoursNow + " yours now");
    if (att.stale) parts.push(att.stale + " stale");
    if (att.blocked) parts.push(att.blocked + " blocked");
    if (att.gates) parts.push(att.gates + (att.gates === 1 ? " gate" : " gates"));
    return parts.join(" · ");
  }

  function waitText(view) {
    // slices that wait on the run, not on the owner: counted apart from "blocked", never drawn red
    const counts = view.counts || {};
    const parts = [];
    if (counts.paused) parts.push(counts.paused + " paused");
    if (counts.waiting) parts.push(counts.waiting + " waiting");
    return parts.join(" · ");
  }

  function goItem(go) {
    // the go switch is shown, never switched: the board is read-only
    const value = el("span");
    if (go.on) {
      add(value, el("span", "acc", "on for " + (go.section === "run" ? "the run" : go.section || "this section")));
      add(value, el("span", "dim", " · "), el("span", "mono hint", "/roadmap:ask"), el("span", "dim", " switches it off"));
    } else {
      add(value, el("span", "dim", "off"), el("span", "dim", " · "), el("span", "mono hint", "/roadmap:go"),
        el("span", "dim", " switches it on"));
    }
    return stripItem("go", value);
  }

  function modelsItem(models) {
    const name = (tier) => tier || "unknown";
    const value = el("span");
    add(value, "judgement " + name(models.top) + ", building " + name(models.builder));
    add(value, el("span", "dim", models.source === "roadmap" ? " (this roadmap's)" : " (machine defaults)"));
    return stripItem("models", value);
  }

  function renderStrip(view) {
    clear(strip);
    const name = el("span", "", view.slug);
    add(name, el("span", "dim", " · " + view.repo + (view.trunk ? " · " + view.trunk : "")));
    strip.appendChild(stripItem("roadmap", name));
    const statusItem = stripItem("status", view.status);
    if (String(view.status).endsWith("waiting on you")) statusItem.lastChild.classList.add("acc");
    strip.appendChild(statusItem);
    strip.appendChild(stripItem("wave", view.wave));
    const leads = el("span");
    add(leads, el("span", "acc", view.leads.live), el("span", "dim", "/" + view.leads.cap));
    strip.appendChild(stripItem("leads", leads));
    strip.appendChild(stripItem("policy", view.policy));
    const repos = view.repos || [];
    if (repos.length) strip.appendChild(stripItem("repos", repos.map((r) => r.name + " (" + r.trunk + ")").join(", ")));
    const att = attentionText(view);
    const attItem = stripItem("attention", att || "none");
    attItem.lastChild.classList.add(att ? "bad" : "none");
    strip.appendChild(attItem);
    const waits = waitText(view);
    if (waits) strip.appendChild(stripItem("on the run", waits));
    if (view.go) strip.appendChild(goItem(view.go));
    if (view.models) strip.appendChild(modelsItem(view.models));
    if (view.next_command && view.next_command !== "none") {
      const next = stripItem("next", view.next_command);
      next.lastChild.classList.add("mono");
      strip.appendChild(next);
    }
    const last = stripItem("last event", view.last_event ? logParts(view.last_event).filter(Boolean).join(" ") : "none", "last");
    last.lastChild.classList.add("mono");
    if (view.last_event) last.title = view.last_event;
    strip.appendChild(last);
    if (!copyData) strip.appendChild(saveBox(Boolean(payload.frozen)));
  }

  // ------------------------------------------------------------------ save a copy

  // made once and put back after each render of the strip, so its line survives the next poll
  const saver = { box: null, button: null, note: null };

  function saveBox(frozen) {
    if (!saver.box) {
      saver.box = el("div", "save");
      saver.button = el("button", "", "Save a copy");
      saver.button.type = "button";
      saver.button.title = "Save this board as one HTML file that opens without the board";
      saver.button.addEventListener("click", saveCopy);
      saver.note = el("span", "dim");
      add(saver.box, saver.button, saver.note);
    }
    saver.box.classList.toggle("now", frozen);
    return saver.box;
  }

  function localStamp(date) {
    // "2026-12-19 23:41" in this computer's time
    const pad = (n) => String(n).padStart(2, "0");
    return date.getFullYear() + "-" + pad(date.getMonth() + 1) + "-" + pad(date.getDate()) + " "
      + pad(date.getHours()) + ":" + pad(date.getMinutes());
  }

  function saveCopy() {
    if (!payload || !payload.roadmaps || !payload.roadmaps.length) return;
    const saved = localStamp(new Date());
    // the views only: the board's own pid, build and read stamps stay out of the file
    const data = { generated_at: payload.generated_at, roadmaps: payload.roadmaps, saved: saved };
    if (payload.frozen) data.frozen = true;
    const slug = String(payload.roadmaps[0].slug || "board").replace(/[^A-Za-z0-9._-]/g, "-");
    const name = "roadmap-" + slug + "-" + saved.slice(0, 10) + ".html";
    saver.note.textContent = "";
    const get = (path) => fetch(path, { cache: "no-store" })
      .then((response) => (response.ok ? response.text() : Promise.reject(new Error("HTTP " + response.status))));
    Promise.all([get("/"), get("/board.css"), get("/board.js")]).then(([index, css, js]) => {
      const html = boardCopyHtml(index, css, js, data);
      if (!html) {
        saver.note.textContent = " The page could not be copied, so no copy was saved.";
        return;
      }
      const url = URL.createObjectURL(new Blob([html], { type: "text/html;charset=utf-8" }));
      const a = el("a");
      a.href = url;
      a.download = name;
      document.body.appendChild(a);
      a.click();
      document.body.removeChild(a);
      window.setTimeout(() => URL.revokeObjectURL(url), 10000);
      saver.note.textContent = " Saved as " + name + ".";
    }, () => {
      saver.note.textContent = " The board did not answer, so no copy was saved.";
    });
  }

  // ------------------------------------------------------------------ cards

  function pillOf(card) {
    if (card.status === "blocked") {
      // a cut conflict: with an agent (quiet), or a question for the owner (red like any block)
      const cut = card.cut || null;
      if (cut && cut.state === "resolving") return ["p-queued", "resolving"];
      if (cut && cut.state === "question") return ["p-stale", "needs you"];
      return ["p-stale", "blocked"];
    }
    // paused: a lead the run relaunches by itself (usage limit, lead slot); never a red pill
    if (card.status === "paused") return ["p-queued", "paused"];
    // waiting on a lead slot, its dependencies or a later wave: a quiet pill, the line below says which
    if (card.waiting) return ["p-queued", "waiting"];
    if (card.flags.includes("stale")) return ["p-stale", "stale " + (card.age_min === null ? "?" : card.age_min) + "m"];
    if (card.flags.includes("gone")) return ["p-stale", "gone"];
    if (card.status === "building") return ["p-build", "building"];
    if (card.status === "pr-open") return ["p-pr", "pr-open"];
    if (card.status === "merged") return ["p-merged", "merged"];
    if (card.status === "discussing") return ["p-discuss", "discussing"];
    if (card.status === "settled") return ["p-settled", "settled"];
    return ["p-queued", card.status];
  }

  function sparkline(card) {
    const hb = card.heartbeat;
    const max = Math.max(1, ...hb);
    const spark = el("span", "spark");
    let quietFrom = hb.length;
    if (card.flags.includes("stale")) {
      while (quietFrom > 0 && hb[quietFrom - 1] === 0) quietFrom -= 1;
    }
    hb.forEach((n, i) => {
      const bar = el("i", n > 0 ? "a" : i >= quietFrom ? "r" : "");
      bar.style.height = 3 + Math.round((11 * n) / max) + "px";
      spark.appendChild(bar);
    });
    return spark;
  }

  function sliceCard(card) {
    const node = el("div", "sc");
    if (card.status === "building" && card.led === "on") node.classList.add("hot");
    if (card.led === "bad") node.classList.add("bad");
    node.title = card.title;

    const title = el("div", "t");
    add(title, el("span", "led " + card.led), card.id);
    node.appendChild(title);

    if (card.description) {
      // one line, ellipsised; the full sentence on hover
      const desc = el("div", "d", card.description);
      desc.title = card.description;
      node.appendChild(desc);
    }

    const meta = el("div", "m");
    if (card.size) add(meta, card.size);
    if (card.tunes) add(meta, card.size ? " " : "", el("span", "badge tune", "tune"));
    const parts = [card.lead_id || "no lead yet"];
    if (card.pr_number) parts.push("PR #" + card.pr_number);
    add(meta, (meta.firstChild ? " · " : "") + parts.join(" · "));
    if (card.repo) add(meta, " · ", el("span", "badge repo", card.repo));
    if (card.contract) add(meta, " · ", el("span", "badge", "/contract"));
    if (card.relaunches > 0) add(meta, " · relaunch " + card.relaunches);
    node.appendChild(meta);

    const [pillCls, pillText] = pillOf(card);
    node.appendChild(el("span", "pill " + pillCls, pillText));
    if (card.wait_line) node.appendChild(el("div", "m wait", card.wait_line));

    // the sparkline only where there is something to show: a live lead, or recent activity
    const showSpark = card.heartbeat.length > 0 && (card.status === "building" || card.heartbeat.some((n) => n > 0));
    const showAge = card.status === "building" && card.age_min !== null;
    if (showSpark || showAge) {
      const hb = el("div", "hb");
      hb.appendChild(showSpark ? sparkline(card) : el("span"));
      if (showAge) {
        const stale = card.flags.includes("stale");
        hb.appendChild(el("span", "age" + (stale ? " bad" : ""), stale ? card.age_min + "m" : "beat " + card.age_min + "m"));
      }
      node.appendChild(hb);
    }

    if (card.tasks.total > 0) {
      let barCls = "bar";
      if (card.led === "bad") barCls += " r";
      else if (card.status === "pr-open" || card.status === "merged") barCls += " g";
      const bar = el("div", barCls);
      const fill = el("i");
      fill.style.width = Math.round((100 * card.tasks.done) / card.tasks.total) + "%";
      bar.appendChild(fill);
      node.appendChild(bar);
    }

    const mono = [];
    if (card.tasks.total > 0) mono.push(card.tasks.done + "/" + card.tasks.total);
    if (card.port) mono.push(":" + card.port);
    if (mono.length) node.appendChild(el("div", "m mono", mono.join(" · ")));

    if (card.deps_up.length || card.deps_down.length) {
      const deps = el("div", "deps");
      for (const [list, dir] of [[card.deps_up, "up"], [card.deps_down, "down"]]) {
        for (const dep of list) {
          const chip = el("span", "dep " + dir);
          add(chip, el("span", "d " + dotClass(dep.status)), dep.id);
          chip.title = dep.id + " (" + dep.status + ")";
          deps.appendChild(chip);
        }
      }
      node.appendChild(deps);
    }
    return node;
  }

  function gateWho(card, ownerShown) {
    // ownerShown: the card's state line already says "yours", so this line leaves it out
    const owner = ownerShown ? "" : card.owner === "user" ? "yours" : card.owner;
    let holds = "advisory";
    if (card.blocks.length) holds = "blocks " + card.blocks.join(", ");
    else if (card.gate_kind === "release") holds = "blocks done";
    return [owner, holds].filter(Boolean).join(" · ");
  }

  function gateNow(card) {
    // the derived state as one line; "" for a done gate (its pill says it) and for an older
    // payload without `state`
    if (card.state === "waiting") return "waits for " + (card.waits_for || "its slices");
    if (card.state === "ready") return card.owner === "user" ? "yours · act now" : "ready";
    return "";
  }

  function gateCard(card) {
    const yoursNow = card.state === "ready" && card.owner === "user";
    const node = el("div", "sc gate" + (card.state ? " " + card.state : "") + (yoursNow ? " now" : ""));
    node.title = card.title;
    node.appendChild(el("div", "t dim", "gate · " + card.id));
    const now = gateNow(card);
    if (now) node.appendChild(el("div", "m state" + (yoursNow ? " now" : ""), now));
    const quiet = card.gate_kind === "advisory" || card.state === "done";
    node.appendChild(el("div", "m" + (quiet ? "" : " red"), gateWho(card, yoursNow)));
    if (card.done_when) node.appendChild(el("div", "m", card.done_when));
    if (card.preview_url && card.state !== "done") node.appendChild(add(el("div", "m"), safeLink(card.preview_url)));
    const look = card.look_at && card.state !== "done" ? lookAt(card.look_at, true) : null;
    if (look) node.appendChild(add(el("div", "m"), look));
    if (card.state === "done") node.appendChild(el("span", "pill p-merged", "done"));
    else if (card.line) node.appendChild(el("div", "m mono dim", card.line));
    else if (card.note) node.appendChild(rich("div", "m dim", card.note));
    return node;
  }

  function closeCard(card) {
    const node = el("div", "sc gate close" + (card.state === "released" ? " released" : ""));
    node.title = card.title;
    node.appendChild(el("div", "t dim", card.title));
    node.appendChild(el("div", "m" + (card.state === "merged" ? " red" : ""), [card.owner, card.text].filter(Boolean).join(" · ")));
    for (const line of card.lines) node.appendChild(rich("div", "m", line));
    return node;
  }

  function cardFor(card) {
    if (card.kind === "gate") return gateCard(card);
    if (card.kind === "close") return closeCard(card);
    return sliceCard(card);
  }

  function renderBoard(view) {
    for (const child of Array.from(board.children)) {
      if (child !== links) board.removeChild(child);
    }
    for (const col of view.columns) {
      const column = el("div", "col");
      const heading = el("h4", "", col.title);
      heading.appendChild(el("span", "", col.cards.filter((c) => c.kind === "slice").length));
      column.appendChild(heading);
      for (const card of col.cards) {
        const node = cardFor(card);
        node.dataset.id = card.id;
        if (card.id === ui.open) node.classList.add("open");
        column.appendChild(node);
      }
      board.appendChild(column);
    }
    parkedLine.textContent = view.parked.length ? "parked: " + view.parked.join(", ") : "";
  }

  // ------------------------------------------------------------------ drawer

  function section(label, ...children) {
    const sec = el("div", "sec");
    sec.appendChild(el("div", "k", label));
    add(sec, ...children);
    return sec;
  }

  function depList(list) {
    const box = el("div");
    for (const dep of list) {
      add(box, el("div", "", dep.id));
      box.lastChild.appendChild(el("span", "dim", " (" + dep.status + ")"));
    }
    return box;
  }

  function checklistSection(card) {
    const items = card.checklist;
    const label = "checklist · " + card.tasks.done + "/" + card.tasks.total;
    if (!items.length) return section(label, el("div", "dim", "no checklist yet"));
    const cur = items.findIndex((t) => !t.done);
    const start = Math.max(0, Math.min(cur < 0 ? items.length : cur, items.length) - 4);
    const end = Math.min(items.length, start + 10);
    const box = el("div");
    if (start > 0) box.appendChild(el("div", "task dim", "… " + start + " done"));
    for (let i = start; i < end; i += 1) {
      const t = items[i];
      const row = el("div", "task" + (t.done ? " done" : i === cur ? " cur" : ""));
      add(row, el("span", "cb"), el("span", "", t.text));
      box.appendChild(row);
    }
    if (end < items.length) box.appendChild(el("div", "task dim", "… " + (items.length - end) + " more"));
    return section(label, box);
  }

  function logSection(lines) {
    const box = el("div", "log");
    if (!lines.length) box.appendChild(el("div", "dim", "nothing logged"));
    for (const line of lines.slice(-8)) {
      const [time, text] = logParts(line);
      const row = el("div");
      if (time) row.appendChild(el("span", "t", time));
      add(row, text);
      box.appendChild(row);
    }
    return section("recent", box);
  }

  function drawerHead(title) {
    const h = el("h5", "", title);
    const close = el("button", "", "×");
    close.type = "button";
    close.title = "Close (Esc)";
    close.addEventListener("click", () => setOpen(null));
    h.appendChild(close);
    return h;
  }

  function fillSliceDrawer(card, view) {
    drawer.appendChild(drawerHead(card.id));
    if (card.title) drawer.appendChild(el("div", "name", card.title));
    const sub = [card.size, "wave " + (card.wave || view.wave), card.lead_id || "no lead yet"];
    if (card.relaunches > 0) sub.push("relaunch " + card.relaunches);
    const subLine = el("div", "sub", sub.filter(Boolean).join(" · "));
    if (card.model) add(subLine, " · ", el("span", "model", card.model));
    drawer.appendChild(subLine);
    if (card.repo) {
      // built in another repository: its trunk and home, not this roadmap's
      const repo = (view.repos || []).find((r) => r.name === card.repo) || {};
      drawer.appendChild(el("div", "sub mono", [card.repo, repo.trunk, repo.home].filter(Boolean).join(" · ")));
    }
    if (card.description) drawer.appendChild(section("what", el("div", "", card.description)));
    if (card.tunes) {
      const tuned = findCard(view, card.tunes);
      drawer.appendChild(section("tunes", depList([{ id: card.tunes, status: tuned ? tuned.status : "unknown" }])));
    }
    drawer.appendChild(section(card.flags.includes("stale") ? "why stale" : "why", el("div", "", card.why)));
    if (card.codex_result) {
      const failed = card.codex_result.startsWith("failed:");
      drawer.appendChild(el("div", "codex" + (failed ? " bad" : ""), "codex: " + card.codex_result));
    }
    drawer.appendChild(checklistSection(card));
    if (card.deps_up.length) drawer.appendChild(section("depends on", depList(card.deps_up)));
    if (card.deps_down.length) drawer.appendChild(section("waited on by", depList(card.deps_down)));
    if (card.worktree) {
      const where = [card.branch, card.port ? ":" + card.port : "", card.wiki_notes + " raw notes"];
      drawer.appendChild(section("worktree", el("div", "mono path", card.worktree),
        el("div", "dim", where.filter(Boolean).join(" · "))));
    }
    if (card.pr_number || card.pr_url) {
      const label = card.pr_number ? "PR #" + card.pr_number : "pull request";
      drawer.appendChild(section("pull request", card.pr_url ? safeLink(card.pr_url, label) : el("div", "", label)));
    }
    drawer.appendChild(logSection(card.log));
    if (card.action) {
      // text only, one block per line (a cut question's three reply lines)
      const act = el("div", "act");
      card.action.split("\n").forEach((line, i) => add(act, i ? el("span", "mono", line) : line));
      drawer.appendChild(act);
    }
  }

  function fillGateDrawer(card) {
    drawer.appendChild(drawerHead("gate · " + card.id));
    if (card.title) drawer.appendChild(el("div", "name", card.title));
    drawer.appendChild(el("div", "sub", [card.owner === "user" ? "yours" : card.owner, card.gate_kind].filter(Boolean).join(" · ")));
    if (card.state) {
      const box = el("div", "", card.state === "ready" && card.owner === "user" ? "ready · yours, act now" : card.state);
      if (card.state === "waiting") box.appendChild(el("div", "dim", "waits for " + (card.waits_for || "its slices")));
      drawer.appendChild(section("state", box));
    }
    drawer.appendChild(section("holds", el("div", "", gateWho(card))));
    if (card.done_when) drawer.appendChild(section("done when", el("div", "", card.done_when)));
    if (card.preview_url) drawer.appendChild(section("preview", safeLink(card.preview_url)));
    if (card.look_at) drawer.appendChild(section("look at", lookAt(card.look_at, false)));
    if (card.kickoff) drawer.appendChild(section("kickoff", el("div", "mono path", card.kickoff)));
    if (card.you_path) drawer.appendChild(section("instructions", el("div", "mono path", card.you_path)));
    if (card.state === "done") return;
    if (card.line) {
      const act = el("div", "act", "When it is done, type:");
      act.appendChild(el("span", "mono", card.line));
      drawer.appendChild(act);
    } else if (card.detail) {
      drawer.appendChild(rich("div", "act calm", card.detail));
    }
  }

  function fillCloseDrawer(card, view) {
    drawer.appendChild(drawerHead(card.title));
    drawer.appendChild(el("div", "sub", [card.owner, card.state].filter(Boolean).join(" · ")));
    drawer.appendChild(el("div", "name", card.text));
    if (card.lines.length) {
      const box = el("div");
      for (const line of card.lines) box.appendChild(rich("div", "", line));
      drawer.appendChild(section("close", box));
    }
    if (card.state === "released" && view.closing_message) {
      drawer.appendChild(section("closing message", richBlock(view.closing_message)));
    }
    if (card.preview_url) drawer.appendChild(section("preview", safeLink(card.preview_url)));
    if (card.you_path) drawer.appendChild(section("instructions", el("div", "mono path", card.you_path)));
  }

  function renderDrawer(view) {
    clear(drawer);
    const card = findCard(view, ui.open);
    if (!card) ui.open = null;
    drawer.hidden = !card;
    layout.classList.toggle("open", Boolean(card));
    if (!card) return;
    if (card.kind === "gate") fillGateDrawer(card);
    else if (card.kind === "close") fillCloseDrawer(card, view);
    else fillSliceDrawer(card, view);
  }

  function setOpen(id) {
    ui.open = id;
    for (const node of board.querySelectorAll(".sc.open")) node.classList.remove("open");
    const node = id ? cardNode(id) : null;
    if (node) node.classList.add("open");
    renderDrawer(currentView());
    drawLinks(); // the board width changed with the drawer
  }

  // ------------------------------------------------------------------ hover connectors

  const LINE_COLOURS = { needs: "#c084fc", feeds: "#38bdf8" };

  // one <defs> with the two arrowheads, made once; clearLinks keeps it
  const linkDefs = (function makeDefs() {
    const defs = document.createElementNS(SVG_NS, "defs");
    for (const side of Object.keys(LINE_COLOURS)) {
      const marker = document.createElementNS(SVG_NS, "marker");
      marker.setAttribute("id", "arrow-" + side);
      marker.setAttribute("viewBox", "0 0 10 10");
      marker.setAttribute("refX", "8");
      marker.setAttribute("refY", "5");
      marker.setAttribute("markerWidth", "5");
      marker.setAttribute("markerHeight", "5");
      marker.setAttribute("orient", "auto");
      const head = document.createElementNS(SVG_NS, "path");
      head.setAttribute("d", "M 0 0 L 10 5 L 0 10 z");
      head.setAttribute("fill", LINE_COLOURS[side]);
      marker.appendChild(head);
      defs.appendChild(marker);
    }
    links.appendChild(defs);
    return defs;
  })();

  function clearLinks() {
    for (const node of Array.from(links.childNodes)) {
      if (node !== linkDefs) links.removeChild(node);
    }
    for (const node of board.querySelectorAll(".sc .tag")) node.parentNode.removeChild(node);
    for (const node of board.querySelectorAll(".sc.linked, .sc.faded")) node.classList.remove("linked", "faded");
  }

  function gateLine(a, b, origin) {
    // a gate's lines to the slices it holds: the original connector, unchanged
    const ay = a.top + a.height / 2 - origin.top;
    const by = b.top + b.height / 2 - origin.top;
    let ax;
    let bx;
    let c1;
    let c2;
    if (Math.abs(a.left - b.left) < 4) {
      // same column: leave and re-enter on the right edge, bowing outwards
      ax = a.right - origin.left;
      bx = b.right - origin.left;
      c1 = ax + 28;
      c2 = bx + 28;
    } else if (b.left > a.left) {
      ax = a.right - origin.left;
      bx = b.left - origin.left;
      c1 = (ax + bx) / 2;
      c2 = c1;
    } else {
      ax = a.left - origin.left;
      bx = b.right - origin.left;
      c1 = (ax + bx) / 2;
      c2 = c1;
    }
    const path = document.createElementNS(SVG_NS, "path");
    path.setAttribute("d", "M " + ax + " " + ay + " C " + c1 + " " + ay + ", " + c2 + " " + by + ", " + bx + " " + by);
    path.setAttribute("stroke", "#8ab4f8");
    path.setAttribute("stroke-width", "1.5");
    path.setAttribute("fill", "none");
    path.setAttribute("stroke-dasharray", "4 3");
    path.setAttribute("opacity", ".8");
    links.appendChild(path);
  }

  function sideLine(a, b, origin, side, merged) {
    // a = the hovered card, b = the linked one. The line runs the way the code flows, from the
    // dependency to the dependent. In one column a needs line leaves b's left edge for a's left
    // edge, bowing left, and a feeds line leaves a's right edge for b's right edge, bowing right.
    // Across columns both attach at the facing edges, so no line crosses the hovered card.
    const dep = side === "needs" ? b : a;
    const dependent = side === "needs" ? a : b;
    const sy = dep.top + dep.height / 2 - origin.top;
    const ey = dependent.top + dependent.height / 2 - origin.top;
    let sx;
    let ex;
    let c1;
    let c2;
    if (Math.abs(a.left - b.left) < 4 && side === "needs") {
      sx = b.left - origin.left;
      ex = a.left - origin.left;
      c1 = sx - 28;
      c2 = ex - 28;
    } else if (Math.abs(a.left - b.left) < 4) {
      sx = a.right - origin.left;
      ex = b.right - origin.left;
      c1 = sx + 28;
      c2 = ex + 28;
    } else {
      const depOnRight = dep.left > dependent.left;
      sx = (depOnRight ? dep.left : dep.right) - origin.left;
      ex = (depOnRight ? dependent.right : dependent.left) - origin.left;
      c1 = (sx + ex) / 2;
      c2 = c1;
    }
    const path = document.createElementNS(SVG_NS, "path");
    path.setAttribute("d", "M " + sx + " " + sy + " C " + c1 + " " + sy + ", " + c2 + " " + ey + ", " + ex + " " + ey);
    path.setAttribute("stroke", LINE_COLOURS[side]);
    path.setAttribute("stroke-width", "2");
    path.setAttribute("fill", "none");
    if (!merged) path.setAttribute("stroke-dasharray", "5 4");
    path.setAttribute("marker-end", "url(#arrow-" + side + ")");
    links.appendChild(path);
  }

  function drawLinks() {
    clearLinks();
    const view = currentView();
    const from = ui.hover ? cardNode(ui.hover) : null;
    const hovered = findCard(view, ui.hover);
    if (!view || !from || !hovered || hovered.kind === "close") return;
    const origin = board.getBoundingClientRect();
    const a = from.getBoundingClientRect();
    const linked = linkedIds(hovered);
    const lit = new Set([hovered.id]);
    const sides = hovered.kind === "gate" ? [[linked.down, "gate"]] : [[linked.up, "needs"], [linked.down, "feeds"]];
    for (const [list, side] of sides) {
      for (const dep of list) {
        const target = cardNode(dep.id);
        if (!target) continue;
        lit.add(dep.id);
        target.classList.add("linked");
        const b = target.getBoundingClientRect();
        if (side === "gate") {
          gateLine(a, b, origin);
          continue;
        }
        target.appendChild(el("span", "tag " + side, side === "needs" ? "needs · " + dep.status : "feeds"));
        sideLine(a, b, origin, side, dep.status === "merged");
      }
    }
    for (const node of board.querySelectorAll(".sc")) {
      if (!lit.has(node.dataset.id)) node.classList.add("faded");
    }
  }

  function setHover(id) {
    if (id === ui.hover) return;
    ui.hover = id;
    drawLinks();
  }

  board.addEventListener("mouseover", (event) => {
    const node = event.target.closest(".sc");
    setHover(node ? node.dataset.id : null);
  });
  board.addEventListener("mouseleave", () => setHover(null));
  board.addEventListener("click", (event) => {
    if (event.target.closest("a, button")) return;
    const node = event.target.closest(".sc");
    if (!node) return;
    setOpen(node.dataset.id === ui.open ? null : node.dataset.id);
  });
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && ui.open) setOpen(null);
  });
  window.addEventListener("resize", drawLinks);
  function hashKey() {
    const raw = window.location.hash.slice(1);
    try {
      return decodeURIComponent(raw) || null;
    } catch (err) {
      return raw || null;  // a malformed escape such as #%E0 must not blank the board
    }
  }

  window.addEventListener("hashchange", () => {
    ui.key = hashKey();
    ui.open = null;
    ui.hover = null;
    render();
  });

  // ------------------------------------------------------------------ running now, integration

  const ROLE_WORDS = {
    lead: "lead", planner: "planner", integrator: "integrator", librarian: "librarian",
    cut: "cut agent", "merge-forward": "merge-forward",
  };

  function agentSubject(agent) {
    return /^\d+$/.test(agent.subject) ? "wave " + agent.subject : agent.subject;
  }

  function sinceText(iso) {
    // today's agents show the time, older ones the date as well
    const t = isoTime(iso, false);
    if (!t) return "";
    const day = String(iso).slice(0, 10);
    const now = new Date();
    const pad = (n) => String(n).padStart(2, "0");
    const today = now.getFullYear() + "-" + pad(now.getMonth() + 1) + "-" + pad(now.getDate());
    return day === today ? t : day + " " + t;
  }

  function agentRow(agent) {
    const row = el("div", "agent" + (agent.mark ? " " + agent.mark : ""));
    add(row, el("span", "role", ROLE_WORDS[agent.role] || agent.role));
    const what = el("span", "what");
    add(what, el("span", "mono", agent.name), agent.subject ? el("span", "dim", " · " + agentSubject(agent)) : null);
    if (agent.attempt > 1) add(what, el("span", "dim", " · attempt " + agent.attempt));
    row.appendChild(what);
    row.appendChild(el("span", "since", agent.since ? "since " + sinceText(agent.since) : "start time not recorded"));
    row.appendChild(el("span", "beat", agent.age === null ? "no sign of life yet" : "last sign of life " + agent.age + "m ago"));
    if (agent.mark) row.appendChild(el("span", "mark " + agent.mark, agent.mark));
    return row;
  }

  function stepText(step) {
    switch (step.kind) {
      case "started": return "integration started";
      case "merging": return "merging " + step.id;
      case "merged": return step.id + " merged" + (step.via ? " through the cut of " + step.via : "");
      case "conflict": return "conflict on " + step.id + ": integrator started";
      case "checks-passed": return "checks " + step.id + " passed";
      case "checks-failed": return "checks " + step.id + " failed";
      case "opened": return "PR #" + step.pr + " opened";
      case "landed": return "PR #" + step.pr + " merged";
      case "closed": return "slice PRs closed";
      default: return step.kind;
    }
  }

  function integrationBlock(integ) {
    const box = el("div", "integ");
    const head = el("div", "k", "integration · wave " + integ.wave);
    if (integ.blocked) head.appendChild(el("span", "mark dead", "blocked"));
    box.appendChild(head);
    const seq = el("ol", "steps");
    integ.steps.forEach((step, i) => {
      const current = i === integ.steps.length - 1 && !integ.landed;
      const li = el("li", "step" + (current ? " current" : "") + (step.kind === "checks-failed" ? " failed" : ""));
      add(li, el("span", "", stepText(step)));
      if (step.stamp) li.appendChild(el("span", "dim", " " + isoTime(step.stamp, false)));
      if (current) li.setAttribute("aria-current", "step");
      seq.appendChild(li);
    });
    box.appendChild(seq);
    if (integ.needs_checks.length && !integ.landed) {
      box.appendChild(el("div", "m", "checks still to run: " + integ.needs_checks.join(", ")));
    }
    return box;
  }

  function renderRunning(view) {
    clear(running);
    const agents = view.agents || [];
    const integ = view.integration || null;
    running.hidden = !agents.length && !integ;
    if (running.hidden) return;
    if (agents.length) {
      const list = el("div", "agents");
      list.appendChild(el("div", "k", "running now · " + agents.length));
      for (const agent of agents) {
        list.appendChild(agentRow(agent));
        for (const helper of agent.helpers || []) {
          const line = el("div", "helper");
          add(line, el("span", "dim", "└ helper "), el("span", "mono", helper.name),
            el("span", "dim", helper.since ? " · since " + sinceText(helper.since) : ""));
          list.appendChild(line);
        }
      }
      running.appendChild(list);
    }
    if (integ) running.appendChild(integrationBlock(integ));
  }

  // ------------------------------------------------------------------ render

  function render() {
    const view = currentView();
    if (!view) {
      clear(strip);
      clear(running);
      running.hidden = true;
      strip.appendChild(stripItem("roadmap", "waiting for the board…"));
      return;
    }
    ui.key = view.key;
    renderTabs(payload.roadmaps, view);
    renderStrip(view);
    errorLine.textContent = view.error || "";
    errorLine.hidden = !view.error;
    banner.textContent = view.banner || "";
    banner.hidden = !view.banner;
    renderRunning(view);
    renderBoard(view);
    renderDrawer(view);
    if (ui.hover && !findCard(view, ui.hover)) ui.hover = null;
    drawLinks();
    document.title = "Roadmap " + view.slug + (attentionText(view) ? " (!)" : "");
  }

  function apply(next) {
    payload = next;
    render();
  }

  // ------------------------------------------------------------------ data: SSE, polling fallback

  let stream = null;
  let pollTimer = null;
  let retryTimer = null;
  // what the footer says: how the data arrives, when the board last read the state and when it last changed,
  // and when this page last heard from the board (a tick or a poll)
  const link = { mode: "connecting", checked: "", changed: "", lag: 0, heard: Date.now() };

  function renderConn() {
    const stalled = Date.now() - link.heard > STALL_MS;
    const stamps = [];
    if (link.checked) stamps.push("checked " + isoTime(link.checked, true));
    if (link.changed) stamps.push("changed " + isoTime(link.changed, false));
    const head = stalled ? "board has stopped updating" : link.mode;
    // ticks keep arriving but the last read is old: a slow poll, said in grey (the warning below is for silence)
    if (!stalled && link.lag > SLOW_READ_S) stamps.push("board is slow to read the state");
    conn.textContent = [head].concat(stamps).join(" · ");
    conn.classList.toggle("warn", stalled);
  }

  function heard(facts) {
    // `facts`: {checked, changed} from a tick event or a poll; the page has just heard from the board
    link.heard = Date.now();
    if (facts.checked) link.checked = facts.checked;
    if (facts.changed) link.changed = facts.changed;
    link.lag = facts.lag || 0;
    renderConn();
  }

  function fetchState() {
    // `tab=1`: the page's own request, which keeps this tab counted by a frozen board; the tools' never are
    fetch("/api/state?tab=1", { cache: "no-store" })
      .then((response) => (response.ok ? response.json() : Promise.reject(new Error("HTTP " + response.status))))
      .then((data) => {
        apply(data);
        link.mode = "polling every 5 s";
        heard({ checked: data.checked || data.generated_at, changed: data.changed, lag: data.lag });
      })
      .catch(() => {
        link.mode = "board unreachable, retrying";
        renderConn();
      });
  }

  function startPolling() {
    if (pollTimer) return;
    fetchState();
    pollTimer = window.setInterval(fetchState, POLL_MS);
  }

  function stopPolling() {
    if (pollTimer) window.clearInterval(pollTimer);
    pollTimer = null;
  }

  function connect() {
    retryTimer = null;
    if (!("EventSource" in window)) {
      startPolling();
      return;
    }
    stream = new EventSource("/api/events");
    stream.addEventListener("state", (event) => {
      stopPolling();
      apply(JSON.parse(event.data));
      link.mode = "live";
      renderConn();
    });
    // the light event at every poll tick, changed or not; an old page has no listener and ignores it
    stream.addEventListener("tick", (event) => {
      let facts = {};
      try {
        facts = JSON.parse(event.data);
      } catch (err) {
        facts = {};
      }
      heard(facts);
    });
    stream.addEventListener("error", () => {
      if (stream) stream.close();
      stream = null;
      startPolling();
      if (!retryTimer) retryTimer = window.setTimeout(connect, RETRY_STREAM_MS);
    });
  }

  ui.key = hashKey();
  if (copyData) {
    // a saved copy: its own data, no event stream, no request, no reconnect, no "stopped updating"
    let data = null;
    try {
      data = JSON.parse(copyData.textContent);
    } catch (err) {
      data = null;
    }
    if (data) apply(data);
    else render();
    conn.textContent = "A copy saved " + ((data && data.saved) || "earlier") + ". It holds paths on this computer.";
  } else {
    window.setInterval(renderConn, 1000);
    render();
    connect();
  }
})();
