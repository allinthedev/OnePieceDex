/* The page of a wrapped. Everything it shows comes from the JSON the view wrote in #wrapped-data:
   one block per screen, and a block that is missing or empty takes its screen out of the run. */
(() => {
"use strict";
const dataEl = document.getElementById("wrapped-data");
if (!dataEl) return;
const D = JSON.parse(dataEl.textContent);
const RM = matchMedia("(prefers-reduced-motion: reduce)").matches;
const AUTO = !RM;

/* ---------- helpers ---------- */
const $ = (s, r = document) => r.querySelector(s);
const $$ = (s, r = document) => [...r.querySelectorAll(s)];
const esc = s => String(s == null ? "" : s).replace(/[&<>"']/g, c => ({ "&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;" }[c]));
const N = (n, dec = 0) => Number(n || 0).toLocaleString("en-US", { minimumFractionDigits: dec, maximumFractionDigits: dec });
const short = n => n >= 1e6 ? (n / 1e6).toFixed(n >= 1e7 ? 1 : 2).replace(/\.?0+$/, "") + "M" : n >= 1e4 ? Math.round(n / 1e3) + "K" : N(n);
/* a percentage that may be tiny: 12.5, 0.34, 0.004 */
const pct = x => { x = Number(x) || 0; return x >= 10 ? N(x, 1).replace(/\.0$/, "") : x >= 0.1 ? N(x, 2).replace(/0$/, "") : x > 0 ? String(+x.toPrecision(2)) : "0"; };
const MONTHS = ["January","February","March","April","May","June","July","August","September","October","November","December"];
const fmtDate = iso => { const [, m, d] = String(iso).slice(0, 10).split("-").map(Number); return MONTHS[m - 1] + " " + d; };
const hour12 = h => (h % 12 || 12) + (h < 12 ? " AM" : " PM");
const plural = (n, one, many) => n === 1 ? one : (many || one + "s");
/* `image` fields are paths under the media of the panel; what already is an address is left alone */
const MEDIA = D.mediaUrl || "/media/";
const media = p => !p ? null : /^(https?:)?\/\//.test(p) || p[0] === "/" ? p : MEDIA + String(p).split("/").map(encodeURIComponent).join("/");
/* a player who keeps their profile private has no name here */
const who = (name, fallback) => name ? `<b>${esc(name)}</b>` : fallback;
const cnt = (n, o = {}) => `<span data-count="${Number(n) || 0}" data-dec="${o.dec || 0}" data-delay="${o.delay || 0}" data-dur="${o.dur || 1500}" ${o.short ? "data-short" : ""}>${o.short ? short(n) : N(n, o.dec || 0)}${o.suffix || ""}</span>`;
const TYPES = new Set(["fruit", "character", "ship", "weapon"]);
const T = (t, w = 40, cls = "", style = "") => { t = t || {}; const src = media(t.image);
  return `<figure class="tc ${cls}" style="--w:${w}cqw;${style}">
  <div class="tc-art"><svg class="ic${TYPES.has(t.type) ? "" : " plain"}" viewBox="0 0 100 100"><use href="#ic-${TYPES.has(t.type) ? t.type : "compass"}"/></svg>${src ? `<img src="${esc(src)}" alt="">` : ""}</div>
  <figcaption><b>${esc(t.name)}</b>${t.rarity ? `<i>${esc(t.rarity)}</i>` : ""}</figcaption></figure>`; };
const flip = (t, w, d) => `<div class="flip" style="--w:${w}cqw"><div class="flip-in" style="--d:${d}">${T(t, w)}<div class="flip-back"><svg viewBox="0 0 100 100"><use href="#ic-compass"/></svg></div></div></div>`;
const titleLines = name => {
  const w = String(name).split(" "); if (w.length <= 2) return w;
  let best = 1, diff = 1e9;
  for (let i = 1; i < w.length; i++) { const d = Math.abs(w.slice(0, i).join(" ").length - w.slice(i).join(" ").length); if (d < diff) { diff = d; best = i; } }
  return [w.slice(0, best).join(" "), w.slice(best).join(" ")];
};
const RARITY_LABEL = { common: "Common", rare: "Rare", epic: "Epic", legendary: "Legendary", mythic: "Mythic" };
/* Some tables were born during the year: their blocks say since when they count, and the screen says so too. */
const sinceNote = b => {
  const s = b && b.since; if (!s) return "";
  const m = /^(\d{4})-(\d\d)-(\d\d)/.exec(s);
  if (m && m[2] === "01" && +m[3] <= 2) return "";
  const txt = m ? (+m[3] <= 10 ? "early " : +m[3] <= 20 ? "mid-" : "late ") + MONTHS[+m[2] - 1] : String(s);
  return `<p class="since a-fade" style="--d:500">Counted since ${esc(txt)}</p>`;
};

/* ---------- chapters & screens ---------- */
const CH = {
  open: "Welcome aboard", opdex: "OPDex's year", sail: "Setting sail", hunt: "The hunt", hold: "The hold", market: "The market",
  fights: "The fights", routine: "The routine", tavern: "The tavern", title: "Your title"
};
/* Running order. Move an id to move its screen; the chapters follow the order of their first screen. */
const ORDER = [
  "intro",
  "c-treasures", "c-players", "c-events",
  "first", "total", "rank",
  "rarest", "worldfirst", "most", "fast", "slow", "rhythm", "months",
  "specials", "crafts", "dex", "twin",
  "trades", "gifts", "berries", "peak", "auctions",
  "battles", "royale", "crew",
  "passes", "daily", "server", "achievements",
  "level", "messages", "quiz",
  "traits", "title", "recap"
];
const fmtWait = sec => { const d = Math.floor(sec / 86400), h = Math.floor(sec % 86400 / 3600), m = Math.floor(sec % 3600 / 60), s2 = Math.floor(sec % 60);
  return d ? `${d}d ${h}h` : h ? `${h}h ${String(m).padStart(2, "0")}m` : m ? `${m}m ${String(s2).padStart(2, "0")}s` : `${s2}s`; };
/* crew.image is the crew's flag or art (may be a GIF). Without it the page falls back on crew.emoji:
   a unicode character, or a Discord emoji written whole (<:Name:id>), loaded from Discord's CDN. */
const crewArt = c => { if (c.image) return { url: media(c.image) };
  const m = /^<(a?):\w+:(\d+)>$/.exec(c.emoji || ""); if (m) return { url: `https://cdn.discordapp.com/emojis/${m[2]}.${m[1] ? "gif" : "png"}?size=128` };
  return c.emoji ? { text: c.emoji } : {}; };
/* the icon of an achievement: its thumbnail, else its emoji (same two forms as a crew's), else the drawn medal */
const iconOf = m => crewArt({ image: m.image, emoji: m.emoji });
const ROYALE_MODES = { normal: "King of the Sea", hungrygames: "Hungry Games", crewwar: "Crew war" };

/* `src` names the block a screen reads, for its "counted since" line. */
const SCREENS = [
{ id: "intro", ch: "open", dur: 6000, when: d => d.player,
  html: d => `<div class="sun"></div>
    <p class="h2 a-fade">OPDex Wrapped</p>
    <div class="yr" data-fit aria-label="${d.year}">${String(d.year).split("").map((c, i) => `<span style="--d:${250 + i * 130}">${c}</span>`).join("")}</div>
    <p class="p a-up" style="--d:1000">Captain${d.player.name ? ` <b>${esc(d.player.name)}</b>` : ""}, your logbook is ready. Twelve months at sea, one page at a time.</p>
    <p class="s a-fade" style="--d:1900">Tap right for the next page, left to go back. Hold to pause.</p>` },

{ id: "first", ch: "sail", dur: 6500, when: d => d.firstCatch && d.firstCatch.treasure,
  html: d => { const f = d.firstCatch;
    return `<p class="h2 a-up">Your year began on</p>
    <p class="big acc a-left" data-fit style="--d:150;font-size:15cqw">${fmtDate(f.date)}</p>
    ${flip(f.treasure, 46, 700)}
    <p class="p a-up" style="--d:1700"><b>${esc(f.treasure.name)}</b>, caught${f.time ? ` at ${esc(f.time)} UTC` : ""}${f.server ? ` in ${esc(f.server)}` : ""}. ${esc(f.note)}</p>`; } },

{ id: "total", ch: "sail", dur: 7000, when: d => d.catches && d.catches.total > 0,
  html: d => `<div class="rain">${Array.from({ length: 14 }, (_, i) => `<i style="left:${(i * 37) % 96}%;animation-duration:${3.2 + (i % 5) * .7}s;animation-delay:${-(i * .53)}s"></i>`).join("")}</div>
    <p class="h2 a-up">Then you kept going.</p>
    <p class="big a-pop" data-fit style="--d:200;font-size:27cqw">${cnt(d.catches.total, { dur: 2400, delay: 300 })}</p>
    <p class="p a-up" style="--d:600">${plural(d.catches.total, "treasure")} caught this year.${d.catches.perDay >= 1 ? ` That is <b>${N(d.catches.perDay, 1)} a day</b>, every day.` : ""}</p>
    ${(d.catches.byType || []).length ? `<div class="types">${d.catches.byType.map((t, i) => `<div class="a-up" style="--d:${1500 + i * 140}"><svg class="ic"><use href="#ic-${TYPES.has(t.type) ? t.type : "compass"}"/></svg><p><b>${cnt(t.count, { delay: 1600 + i * 140, dur: 900 })}</b><span>${esc(t.label)}</span></p></div>`).join("")}</div>` : ""}` },

{ id: "rank", ch: "sail", dur: 6500, when: d => d.rank && d.rank.percentile >= 1,
  html: d => { const pc = Math.min(100, Math.round(d.rank.percentile));
    return `<p class="h2 a-up">Out of every hundred captains, you sail ahead of ${100 - pc}.</p>
    <div class="fleet">${Array.from({ length: 100 }, (_, i) => i < pc ? `<i class="me" style="--d:${1700 + Math.min(i, 12) * 90}"></i>` : `<i style="--d:${200 + (99 - i) * 11}"></i>`).join("")}</div>
    <p class="big acc a-stamp" style="--d:2100;font-size:19cqw">Top ${pc}%</p>
    <p class="p a-up" style="--d:2500">Rank <b>#${N(d.rank.position)}</b> of ${N(d.rank.outOf)} catchers.</p>`; } },

{ id: "rarest", ch: "hunt", dur: 7000, cls: "s-rarest", when: d => d.rarest && d.rarest.treasure,
  html: d => { const r = d.rarest;
    return `<div class="rays" style="--d:1300"></div>
    <p class="h2 a-fade">One catch outshone the rest.</p>
    <div class="unveil foil" style="border-radius:4cqw">${T(r.treasure, 50)}</div>
    <p class="h1 a-up" data-fit style="--d:1700;white-space:nowrap;align-self:stretch">${esc(r.treasure.name)}</p>
    <div class="row a-up" style="--d:2100;align-self:stretch;text-align:left">
      ${r.spawnRate ? `<div class="stat"><span class="d">${pct(r.spawnRate)}%</span><span class="s">chance to appear on a spawn</span></div>` : ""}
      <div class="stat"><span class="d">${N(r.owners)}</span><span class="s">${plural(r.owners, "captain owns", "captains own")} one.${r.date ? ` Yours came on ${fmtDate(r.date)}.` : ""}</span></div>
    </div>`; } },

{ id: "worldfirst", ch: "hunt", dur: 7000, when: d => d.worldFirst && d.worldFirst.treasure,
  html: d => { const w = d.worldFirst;
    return `<p class="h2 a-up">Before anyone else in OPDex</p>
    <div class="wf"><span class="wf-n a-left" style="--d:200">#1</span>${T(w.treasure, 40)}<span class="wf-rib a-stamp" style="--d:1500">World first</span></div>
    <p class="p a-up" style="--d:1900">On ${fmtDate(w.date)}, you were the very first captain ever to catch <b>${esc(w.treasure.name)}</b>. Everyone who owns one came after you.</p>
    ${w.count > 1 ? `<p class="s a-fade" style="--d:2500"><b>${N(w.count)} world firsts</b> to your name this year.</p>` : ""}`; } },

{ id: "most", ch: "hunt", dur: 6500, when: d => d.mostCaught && (d.mostCaught.top || []).some(x => x && x.treasure),
  html: d => { const t = d.mostCaught.top.filter(x => x && x.treasure).slice(0, 3), max = t[0].count;
    return `<p class="h2 a-up">You and ${esc(t[0].treasure.name)} kept running into each other.</p>
    <div class="fan">${t.slice().reverse().map((x, i, a) => { const k = a.length - 1 - i; return T(x.treasure, 36, "", `--x:${[0, -19, 19][k]}cqw;--r:${[0, -11, 11][k]}deg;z-index:${3 - k}`); }).join("")}
      <span class="times a-stamp" style="--d:1300">×${N(t[0].count)}</span></div>
    <div class="lead3">${t.map((x, i) => `<div class="a-left" style="--d:${1500 + i * 160}"><em class="a-growx" style="--pc:${Math.max(18, x.count / max * 100)}%;--d:${1600 + i * 160}"></em><span>${esc(x.treasure.name)}</span><b>${N(x.count)}</b></div>`).join("")}</div>`; } },

{ id: "fast", ch: "hunt", dur: 6500, when: d => d.fastest && d.fastest.treasure && d.fastest.seconds > 0,
  html: d => { const f = d.fastest;
    return `<p class="h2 a-up">Your fastest hands of the year</p>
    <svg class="watch" viewBox="0 0 100 114"><rect x="43" y="0" width="14" height="12" rx="3" fill="var(--ink)"/><circle cx="50" cy="62" r="46" fill="var(--ink)"/><circle cx="50" cy="62" r="37" fill="var(--bg)"/>
      ${Array.from({ length: 12 }, (_, i) => `<rect x="48.500" y="28" width="3" height="${i % 3 ? 5 : 9}" fill="var(--ink)" transform="rotate(${i * 30} 50 62)"/>`).join("")}
      <g class="hand" style="--deg:${360 + Math.min(f.seconds, 10) / 10 * 360}deg"><rect x="48" y="30" width="4" height="36" rx="2" fill="var(--acc)"/></g><circle cx="50" cy="62" r="5" fill="var(--acc)"/></svg>
    <p class="big acc" style="font-size:24cqw">${cnt(f.seconds, { dec: 2, dur: 1100, delay: 600 })}<span style="font-size:.45em">s</span></p>
    <p class="p a-up" style="--d:1500">That is how long <b>${esc(f.treasure.name)}</b> stayed free on ${fmtDate(f.date)}.</p>
    ${f.average > f.seconds ? `<div class="cmp"><div class="me a-fade" style="--d:1900"><span>You, that day</span><i class="a-growx" style="--pc:${Math.max(4, f.seconds / f.average * 100)}%;--d:2000"></i></div>
      <div class="a-fade" style="--d:2100"><span>Your average</span><i class="a-growx" style="--pc:100%;--d:2200"></i></div></div>` : ""}`; } },

{ id: "slow", ch: "hunt", dur: 7000, when: d => d.slowest && d.slowest.treasure && d.slowest.seconds > 0,
  html: d => { const w = d.slowest;
    return `<p class="h2 a-up">And the one nobody wanted</p>
    <div class="slowrow"><svg class="glass" viewBox="0 0 100 150"><rect class="fr" x="8" y="2" width="84" height="10" rx="4"/><rect class="fr" x="8" y="138" width="84" height="10" rx="4"/>
      <path class="gl" d="M18 12h64v22c0 18-26 30-26 41s26 23 26 41v22H18v-22c0-18 26-30 26-41S18 52 18 34Z"/>
      <path class="sd top" d="M24 30h52v4c0 14-18 22-26 28-8-6-26-14-26-28Z"/><rect class="sd fall" x="48.500" y="62" width="3" height="60"/>
      <path class="sd bot" d="M22 136v-8c0-10 14-16 28-16s28 6 28 16v8Z"/></svg>${T(w.treasure, 30, "a-right", "--d:600")}</div>
    <p class="big acc" data-fit style="font-size:20cqw" data-wait="${Number(w.seconds)}">${fmtWait(w.seconds)}</p>
    <p class="p a-up" style="--d:1200">That is how long <b>${esc(w.treasure.name)}</b> drifted on ${fmtDate(w.date)} before you took pity on it.</p>`; },
  enter: (el, d) => { const n = $("[data-wait]", el); tween(500, 3400, p => n.textContent = fmtWait(Math.max(1, d.slowest.seconds * p))); } },

{ id: "rhythm", ch: "hunt", dur: 7000, when: d => d.rhythm && Math.max(...d.rhythm.hours) > 0,
  html: d => { const r = d.rhythm, mh = Math.max(...r.hours), md = Math.max(...r.days) || 1, dl = ["M","T","W","T","F","S","S"], ti = r.days.indexOf(md);
    return `<p class="h2 a-up">${esc(r.topDay)}s, around ${hour12(r.topHour)}. The sea knows when you show up.</p>
    <svg class="dial" viewBox="-100 -100 200 200">
      ${r.hours.map((v, h) => { const a = (h / 24) * Math.PI * 2 - Math.PI / 2, r0 = 44, r1 = 46 + (v / mh) * 40; return `<line class="a-draw ${h === r.topHour ? "top" : ""}" pathLength="1" style="--d:${300 + h * 45}" x1="${(Math.cos(a) * r0).toFixed(1)}" y1="${(Math.sin(a) * r0).toFixed(1)}" x2="${(Math.cos(a) * r1).toFixed(1)}" y2="${(Math.sin(a) * r1).toFixed(1)}"/>`; }).join("")}
      <text class="mid a-pop" style="--d:1500;transform-box:fill-box;transform-origin:center" y="2">${hour12(r.topHour).split(" ")[0]}</text><text y="14" class="a-fade" style="--d:1500">${hour12(r.topHour).split(" ")[1]}</text>
      <text y="-90">midnight</text><text y="97">noon</text>
    </svg>
    <div class="week">${r.days.map((v, i) => `<div class="${i === ti ? "top" : ""}"><i class="a-grow" style="--h:${(v / md * 78).toFixed(0)}%;--d:${1700 + i * 80}"></i>${dl[i]}</div>`).join("")}</div>
    <p class="s a-fade" style="--d:2300;opacity:.75">Hours on the ship's clock, UTC.</p>`; } },

{ id: "months", ch: "hunt", dur: 7000, when: d => d.months && Math.max(...d.months.counts) > 0,
  html: d => { const m = d.months, mx = Math.max(...m.counts), avg = m.counts.reduce((a, b) => a + b, 0) / 12, ratio = m.counts[m.best] / avg;
    return `<p class="h1 a-up">${MONTHS[m.best]} was your storm.</p>
    <div class="months">${m.counts.map((v, i) => `<div class="${i === m.best ? "top" : ""}" style="--h:${(v / mx * 84).toFixed(1)}%"><i class="a-grow" style="--d:${350 + i * 90}"></i>${i === m.best ? `<b class="a-pop" style="--d:1700">${N(v)}</b>` : ""}</div>`).join("")}</div>
    <div class="mlab">${MONTHS.map(x => `<span>${x[0]}</span>`).join("")}</div>
    <p class="p a-up" style="--d:1900"><b>${N(m.counts[m.best])} ${plural(m.counts[m.best], "catch", "catches")}</b> in one month${ratio >= 1.2 ? `, ${ratio.toFixed(1)} times your usual pace` : ""}.</p>`; } },

{ id: "specials", ch: "hold", dur: 6500, when: d => d.specials && (d.specials.specials > 0 || d.specials.collectors > 0),
  html: d => `<p class="h2 a-up">Some treasures do not come back.</p>
    <div class="row"><div class="stat a-left" style="--d:200"><span class="d acc" style="font-size:17cqw">${cnt(d.specials.specials, { delay: 300 })}</span><span class="s">specials caught</span></div>
      <div class="stat a-right" style="--d:350"><span class="d acc" style="font-size:17cqw">${cnt(d.specials.collectors, { delay: 450 })}</span><span class="s">collector cards</span></div></div>
    <div class="grid4">${(d.specials.highlights || []).filter(Boolean).slice(0, 4).map((t, i) => flip(t, 19.700, 900 + i * 260)).join("")}</div>
    <p class="p a-up" style="--d:2200">Limited runs, event drops, one-offs. They are in your hold now.</p>` },

{ id: "crafts", ch: "hold", dur: 7000, when: d => d.crafts && d.crafts.total > 0,
  html: d => { const f = d.crafts.favorite && d.crafts.favorite.result ? d.crafts.favorite : null;
    return `<p class="h2 a-up">You built what you could not find.</p>
    ${f ? `<div class="forge">${(f.ingredients || []).filter(Boolean).slice(0, 3).map((t, i) => T(t, 25, "ing", `--x:${[-29, 0, 29][i]}cqw;--r:${[-8, 0, 8][i]}deg;animation-delay:${i * 120}ms`)).join("")}<span class="flash"></span>${T(f.result, 40, "res")}</div>` : ""}
    <div class="row a-up" style="--d:2500"><div class="stat" style="flex:0 0 auto"><span class="d acc" style="font-size:15cqw">${cnt(d.crafts.total, { delay: 2500, dur: 900 })}</span><span class="s">${plural(d.crafts.total, "craft")} this year</span></div>
      ${f ? `<p class="p" style="flex:1">Your favourite recipe: <b>${esc(f.result.name)}</b>, forged ${N(f.times)} ${plural(f.times, "time")}.</p>` : ""}</div>`; } },

{ id: "dex", ch: "hold", dur: 6500, when: d => d.dex && d.dex.total > 0,
  html: d => `<p class="h2 a-up">How much of the dex is yours</p>
    <p class="big acc a-pop" style="--d:150;font-size:27cqw">${cnt(Math.round(d.dex.owned / d.dex.total * 100), { delay: 250, dur: 1800 })}%</p>
    <p class="p a-up" style="--d:500"><b>${N(d.dex.owned)}</b> of ${N(d.dex.total)} treasures collected.</p>
    <div class="dexrows">${(d.dex.byType || []).filter(t => t.total > 0).map((t, i) => `<div class="dexrow a-up" style="--d:${900 + i * 150}"><svg class="ic"><use href="#ic-${TYPES.has(t.type) ? t.type : "compass"}"/></svg><div><p><span>${esc(t.label)}</span><span>${N(t.owned)} / ${N(t.total)}</span></p><div class="bar"><i class="a-growx" style="--pc:${(t.owned / t.total * 100).toFixed(1)}%;--d:${1050 + i * 150}"></i></div></div></div>`).join("")}</div>` },

{ id: "twin", ch: "hold", dur: 7000, when: d => d.twin && d.twin.similarity > 0,
  html: d => { const t = d.twin, off = 5 + (100 - t.similarity) * .2;
    return `<p class="h2 a-up">Somewhere out there, a hold looks a lot like yours.</p>
    <div class="venn" style="--off:${off.toFixed(1)}cqw"><div class="a"><span>You</span></div><div class="b"><span>${t.name ? esc(t.name) : "?"}</span></div></div>
    <p class="big acc" style="font-size:24cqw">${cnt(t.similarity, { delay: 900, dur: 1400 })}%</p>
    <p class="p a-up" style="--d:1700">${t.name ? `<b>${esc(t.name)}</b> is your collection twin.` : `Your collection twin is a captain who keeps their name to themselves.`}${t.shared ? ` You both own the same <b>${N(t.shared)}</b> treasures.` : ""}</p>`; } },

{ id: "trades", ch: "market", dur: 6500, src: "trades", when: d => d.trades && d.trades.total > 0,
  html: d => { const t = d.trades, p = t.partner;
    return `<p class="h2 a-up">Deals struck on deck</p>
    <p class="big a-pop" style="--d:150">${cnt(t.total, { delay: 250 })}</p>
    <p class="p a-up" style="--d:450">${plural(t.total, "trade")}, moving <b>${N(t.treasuresMoved)}</b> treasures between holds.</p>
    ${p ? `<div class="swap a-fade" style="--d:900"><div class="plate l">You<b>${esc(d.player.name || "Captain")}</b></div><div class="plate r">Best partner<b>${esc(p.name || "A quiet captain")}</b></div>
      ${T({ name: "", type: "fruit" }, 15, "t1")}${T({ name: "", type: "weapon" }, 15, "t2")}</div>
    <p class="p a-up" style="--d:1400"><b>${N(p.trades)} ${plural(p.trades, "deal")}</b> with ${p.name ? `${esc(p.name)} alone. Send them a wave.` : "a single captain, who keeps their name to themselves."}</p>` : ""}`; } },

/* gifts are one-way: counted apart from the trades, where both sides give */
{ id: "gifts", ch: "market", dur: 6500, src: "trades", when: d => d.trades && (d.trades.giftsSent > 0 || d.trades.giftsReceived > 0),
  html: d => { const t = d.trades, gave = t.giftsSent > 0, p = !(t.total > 0) && t.partner;
    return `<p class="h2 a-up">${gave ? "Some things you just gave away." : "The sea was kind to you."}</p>
    <svg class="gift a-up" style="--d:150" viewBox="0 0 100 100">
      ${[[18, 20, 700], [82, 14, 950], [50, 4, 1200]].map(([x, y, dl]) => `<path class="star" style="--d:${dl}" transform="translate(${x} ${y})" d="M0-7 2-2 7 0 2 2 0 7-2 2-7 0-2-2Z"/>`).join("")}
      <rect class="box" x="16" y="46" width="68" height="48" rx="5"/><rect class="rib" x="44" y="46" width="12" height="48"/>
      <g class="lidg"><rect class="lid" x="10" y="32" width="80" height="16" rx="5"/><rect class="rib" x="44" y="32" width="12" height="16"/>
        <path class="rib" d="M50 32c-4-12-22-14-20-4 1 6 12 6 20 4Zm0 0c4-12 22-14 20-4-1 6-12 6-20 4Z"/></g></svg>
    <div class="row"><p class="big acc" style="font-size:24cqw">${cnt(gave ? t.giftsSent : t.giftsReceived, { delay: 500 })}</p><p class="h2 a-up" style="--d:700;padding-bottom:2cqw;flex:1;min-width:0">${gave ? plural(t.giftsSent, "gift") + " sent" : plural(t.giftsReceived, "gift") + " received"}</p></div>
    <p class="p a-up" style="--d:1200">${gave ? `<b>${N(t.treasuresGiven)} ${plural(t.treasuresGiven, "treasure")}</b> handed over with nothing asked in return.${t.giftsReceived > 0 ? ` And <b>${N(t.giftsReceived)}</b> ${plural(t.giftsReceived, "gift")} came back your way.` : ""}`
      : `Other captains handed you ${t.treasuresReceived > 0 ? `<b>${N(t.treasuresReceived)} ${plural(t.treasuresReceived, "treasure")}</b>` : "treasures"} and asked for nothing.`}</p>
    ${p ? `<p class="s a-fade" style="--d:1800">Most of it passed between you and ${who(p.name, "a captain who keeps their name to themselves")}.</p>` : ""}`; } },

{ id: "berries", ch: "market", dur: 6500, src: "berries", when: d => d.berries && (d.berries.earned > 0 || d.berries.spent > 0),
  html: d => { const b = d.berries, mx = Math.max(b.earned, b.spent, 1), net = b.earned - b.spent, s = b.biggestSpend;
    return `<p class="h2 a-up">Berries in, berries out</p>
    <div class="stacks"><div class="stk"><span class="s">Earned</span><span class="d">${cnt(b.earned, { delay: 400, dur: 1900, short: 1 })}</span><i class="a-grow" style="--h:${(b.earned / mx * 62).toFixed(0)}%;--c:var(--pop);--d:400"></i></div>
      <div class="stk"><span class="s">Spent</span><span class="d">${cnt(b.spent, { delay: 700, dur: 1900, short: 1 })}</span><i class="a-grow" style="--h:${(b.spent / mx * 62).toFixed(0)}%;--c:var(--acc);--d:700"></i></div></div>
    <p class="p a-up" style="--d:2300">You closed the year <b>${N(Math.abs(net))} berries ${net >= 0 ? "richer" : "lighter"}</b>.${s && s.amount > 0 ? ` Biggest splurge: ${N(s.amount)} on ${esc(s.label)}.` : ""}</p>`; } },

{ id: "peak", ch: "market", dur: 6500, src: "peakBerries", when: d => d.peakBerries && d.peakBerries.amount > 0,
  html: d => { const k = d.peakBerries;
    return `<p class="h2 a-up">The richest you have ever been</p>
    <svg class="peak" viewBox="0 0 172 100"><path class="hill" d="M0 100 34 62 58 82 76 70 100 100Z"/><path class="hill" d="M112 100 140 58 172 100Z"/>
      <g class="mt"><path d="M34 100 92 18 150 100Z"/><path class="cap" d="M92 18 78 38l8 5 6-6 7 7 7-6Z"/></g>
      <g class="fl"><line class="pole" x1="92" y1="18" x2="92" y2="-2"/><path class="pen" d="M92 -2 112 4 92 10Z"/></g></svg>
    <p class="big" data-fit style="font-size:17cqw">${cnt(k.amount, { delay: 300, dur: 1900 })}</p>
    <p class="p a-up" style="--d:1700">berries in your purse${k.date ? ` on <b>${fmtDate(k.date)}</b>` : ""}. Your highest balance of the year.</p>`; } },

{ id: "auctions", ch: "market", dur: 7000, src: "auctions", when: d => d.auctions && (d.auctions.sold > 0 || d.auctions.won > 0 || d.auctions.bids > 0),
  html: d => { const a = d.auctions, s = a.biggestSale && a.biggestSale.treasure ? a.biggestSale : null;
    return `<p class="h2 a-up">Going once, going twice</p>
    ${s ? `<div class="lot a-up" style="--d:200">${T(s.treasure, 42)}<span class="sold">Sold</span><svg class="gavel" viewBox="0 0 48 48"><g transform="rotate(-45 24 24)"><rect x="9" y="4" width="30" height="16" rx="3"/><rect x="5" y="7" width="6" height="10" rx="2"/><rect x="37" y="7" width="6" height="10" rx="2"/><rect x="21" y="18" width="6" height="30" rx="3"/></g></svg></div>
    <p class="big a-fade" data-fit style="--d:1600;font-size:16cqw">${cnt(s.price, { delay: 1650, dur: 1300 })}</p>
    <p class="p a-up" style="--d:1900">berries for <b>${esc(s.treasure.name)}</b>${s.bids > 0 ? ` after ${N(s.bids)} ${plural(s.bids, "bid")}` : ""}. Your biggest sale.</p>` : ""}
    <div class="row a-up" style="--d:2400"><div class="stat"><span class="d">${N(a.sold)}</span><span class="s">${plural(a.sold, "auction")} sold</span></div><div class="stat"><span class="d">${N(a.won)}</span><span class="s">${plural(a.won, "auction")} won</span></div>${a.bids > 0 ? `<div class="stat"><span class="d">${N(a.bids)}</span><span class="s">${plural(a.bids, "bid")} placed</span></div>` : ""}</div>`; } },

{ id: "battles", ch: "fights", dur: 6500, src: "battles", when: d => d.battles && d.battles.wins + d.battles.losses > 0,
  html: d => { const b = d.battles, tot = b.wins + b.losses, wr = Math.round(b.wins / tot * 100), c = (d.clash || []).filter(x => x && x.image), art = c.length === 2;
    return `<div class="clash ${art ? "art" : ""}">${art
      ? `<img class="sw1" src="${esc(media(c[0].image))}" alt="${esc(c[0].name)}"><img class="sw2" src="${esc(media(c[1].image))}" alt="${esc(c[1].name)}">`
      : `<svg class="sw1" viewBox="0 0 48 48"><use href="#ic-weapon"/></svg><svg class="sw2" viewBox="0 0 48 48"><use href="#ic-weapon"/></svg>`}<i></i></div>
    <p class="h2 a-up" style="--d:700">${N(tot)} ${plural(tot, "fight")}. ${wr >= 50 ? (tot === 1 ? "You walked away from it." : "You walked away from most of them.") : "Every scar is a lesson."}</p>
    <div class="tug" style="--pc:${Math.max(22, Math.min(78, wr))}%"><span class="w">${N(b.wins)} won</span><span class="l">${N(b.losses)} lost</span></div>
    <div class="row a-up" style="--d:1700"><div class="stat"><span class="d acc" style="font-size:13cqw">${cnt(wr, { delay: 1700, dur: 1000 })}%</span><span class="s">win rate</span></div>
      <div class="stat"><span class="d acc" style="font-size:13cqw">${cnt(b.bestStreak, { delay: 1900, dur: 800 })}</span><span class="s">${plural(b.bestStreak, "win")} in a row${b.fighter && b.fighter.name ? `, often with ${esc(b.fighter.name)}` : ""}</span></div></div>`; } },

/* Royale: the King of the Sea and Hungry Games matches the Royale bot reports */
{ id: "royale", ch: "fights", dur: 7000, src: "royale", when: d => d.royale && d.royale.played > 0,
  html: d => { const r = d.royale, won = r.wins > 0;
    const modes = Object.entries(r.modes || {}).filter(([, m]) => m && m.played > 0).sort((a, b) => b[1].played - a[1].played), mx = modes.length ? modes[0][1].played : 1;
    /* twenty captains, knocked out one after the other; the last one standing is you if you ever won */
    const order = [3, 16, 9, 0, 13, 6, 19, 11, 2, 15, 8, 18, 5, 10, 1, 17, 4, 14, 7], last = 12, me = won ? last : 7;
    return `<p class="h2 a-up">${won ? "Last captain standing." : "Into the arena, again and again."}</p>
    <div class="arena" aria-hidden="true">${Array.from({ length: 20 }, (_, i) => i === last ? `<i class="last ${i === me ? "me" : ""}" style="--d:2500"></i>` : `<i class="${i === me ? "me" : ""}" style="--d:${350 + order.indexOf(i) * 110}"></i>`).join("")}</div>
    <div class="row"><p class="big acc" style="font-size:22cqw">${cnt(r.played, { delay: 400, dur: 1500 })}</p><p class="h2 a-up" style="--d:600;padding-bottom:1.8cqw;flex:1;min-width:0">Royale ${plural(r.played, "match", "matches")} entered</p></div>
    <div class="row a-up" style="--d:1500"><div class="stat"><span class="d acc">${N(r.wins)}</span><span class="s">${plural(r.wins, "win")}</span></div>
      ${r.bestPlace >= 1 ? `<div class="stat"><span class="d acc">#${N(r.bestPlace)}</span><span class="s">best finish</span></div>` : ""}
      <div class="stat"><span class="d acc">${N(r.kills)}</span><span class="s">${plural(r.kills, "kill")}</span></div></div>
    ${modes.length ? `<div class="modes">${modes.slice(0, 3).map(([k, m], i) => `<div class="a-left" style="--d:${1900 + i * 160}"><em class="a-growx" style="--pc:${Math.max(30, m.played / mx * 100)}%;--d:${2000 + i * 160}"></em><span>${esc(ROYALE_MODES[k] || k)}</span><b>${N(m.played)} played${m.wins > 0 ? `, ${N(m.wins)} won` : m.bestPlace >= 1 ? `, best #${N(m.bestPlace)}` : ""}</b></div>`).join("")}</div>` : ""}`; } },

{ id: "crew", ch: "fights", dur: 6500, src: "crew", when: d => d.crew && d.crew.name,
  html: d => { const c = d.crew, a = crewArt(c), wars = Math.min(c.warsFought || 0, 60);
    return `<p class="h2 a-up">Nobody sails alone.</p>
    <svg class="flag a-right" style="--d:200" viewBox="0 0 150 100"><defs><clipPath id="crewclip"><circle cx="78" cy="39" r="21"/></clipPath></defs><line class="pole" x1="14" y1="6" x2="14" y2="96"/><g class="cloth"><path d="M18 12q30-10 60 0t60 0v54q-30 10-60 0t-60 0Z"/>
      <g class="mark" ${a.text ? `style="display:none"` : ""}><circle cx="78" cy="39" r="14"/><path d="M78 19v40M58 39h40"/></g>
      ${a.url ? `<image href="${esc(a.url)}" x="${c.image ? 57 : 42}" y="${c.image ? 18 : 3}" width="${c.image ? 42 : 72}" height="${c.image ? 42 : 72}" preserveAspectRatio="xMidYMid ${c.image ? "slice" : "meet"}" ${c.image ? `clip-path="url(#crewclip)"` : ""}/>` : ""}
      ${a.text ? `<text x="78" y="50">${esc(a.text)}</text>` : ""}</g></svg>
    <p class="h1 acc a-up" data-fit style="--d:500;white-space:nowrap">${esc(c.name)}</p>
    <p class="p a-up" style="--d:750">${c.current === false ? "The flag you last fought for. " : c.members > 1 ? `One of ${N(c.members)} sailing under this flag. ` : ""}${c.points > 0 ? `You brought in <b>${cnt(c.points, { delay: 800 })} points</b> for the crew.` : ""}${c.specialty && c.specialty.label && c.points > 0 ? ` Most of them came from “${esc(c.specialty.label)}”.` : ""}</p>
    ${wars ? `<div class="a-up" style="--d:1300"><div class="pens">${Array.from({ length: wars }, (_, i) => `<i class="${i < c.warsWon ? "won" : ""}"></i>`).join("")}</div>
    <p class="s" style="margin-top:1.6cqw"><b>${N(c.warsWon)} crew ${plural(c.warsWon, "war")} won</b> out of ${N(c.warsFought)}</p></div>` : ""}`; } },

{ id: "passes", ch: "routine", dur: 6500, src: "passes", when: d => d.passes && ((d.passes.list || []).length || d.passes.quests > 0),
  html: d => `<p class="h2 a-up">Every event, you climbed the rope.</p>
    ${(d.passes.list || []).filter(p => p && p.maxTier > 0).slice(0, 3).map((p, i) => { const k = 10, hit = Math.round(p.tier / p.maxTier * k);
      return `<div class="pass a-up" style="--d:${250 + i * 350}"><p><span>${esc(p.name)}</span><b>${p.tier >= p.maxTier ? "Completed" : `Tier ${N(p.tier)} of ${N(p.maxTier)}`}</b></p>
      <div class="rope"><em class="a-growx" style="--pc:${Math.min(100, p.tier / p.maxTier * 100)}%;--d:${350 + i * 350}"></em>${Array.from({ length: k }, (_, j) => `<i class="${j < hit ? "hit" : ""}" style="--d:${400 + i * 350 + j * 70}"></i>`).join("")}</div></div>`; }).join("")}
    ${d.passes.quests > 0 ? `<div class="row a-up" style="--d:1700"><div class="stat" style="flex:0 0 auto"><span class="d acc" style="font-size:17cqw">${cnt(d.passes.quests, { delay: 1700 })}</span></div><p class="p" style="flex:1;padding-bottom:1.6cqw">${plural(d.passes.quests, "quest")} ticked off along the way.</p></div>` : ""}` },

{ id: "daily", ch: "routine", dur: 7000, src: "daily", when: d => d.daily && d.daily.claimed > 0,
  html: d => { const dd = d.daily, days = dd.days || "", span = dd.streakSpan || dd.bestStreak || 0;
    return `<p class="h2 a-up">Your /daily, day after day</p>
    ${days ? `<div class="yeargrid">${days.split("").map((c, i) => `<i class="${c === "1" ? (i >= dd.streakStart && i < dd.streakStart + span ? "run" : "on") : ""}" style="--d:${200 + i * 5}"></i>`).join("")}</div>` : ""}
    <div class="row"><p class="big acc" style="font-size:25cqw">${cnt(dd.bestStreak, { delay: 1900, dur: 1100 })}</p><p class="h2 a-up" style="--d:2000;padding-bottom:2cqw">${plural(dd.bestStreak, "day")} in a row</p></div>
    <p class="p a-up" style="--d:2300">Your longest streak. In total you claimed <b>${N(dd.claimed)}</b> ${plural(dd.claimed, "daily", "dailies")}.</p>`; } },

{ id: "server", ch: "routine", dur: 6000, when: d => d.server && d.server.catches > 0,
  html: d => { const s = d.server, n = Math.max(0, Math.min(10, (s.serversPlayed || 1) - 1));
    return `<p class="h2 a-up">Your home port</p>
    <div class="sonar"><b style="--d:0"></b><b style="--d:1000"></b><b style="--d:2000"></b>
      ${Array.from({ length: n }, (_, i) => { const a = i / n * 6.283 + .6, r = 30 + (i % 3) * 8; return `<i class="a-pop" style="--d:${900 + i * 120};left:${(50 + Math.cos(a) * r - 2.6).toFixed(1)}%;top:${(50 + Math.sin(a) * r - 2.6).toFixed(1)}%"></i>`; }).join("")}
      <span class="pin a-pop" style="--d:400">${N(s.share)}%</span></div>
    <p class="h1 a-up" data-fit style="--d:700;white-space:nowrap">${s.name ? esc(s.name) : "One harbour above all"}</p>
    <p class="p a-up" style="--d:1000"><b>${N(s.catches)} ${plural(s.catches, "catch", "catches")}</b> happened ${s.name ? "here" : "in a single server"}, ${N(s.share)}% of your year.${s.serversPlayed > 1 ? ` You dropped anchor in ${N(s.serversPlayed)} servers.` : ""}</p>`; } },

{ id: "achievements", ch: "routine", dur: 7000, when: d => d.achievements && d.achievements.unlocked > 0,
  html: d => { const a = d.achievements, h = (a.highlights || []).filter(m => m && m.name).slice(0, 3), words = ["", "One", "Two", "Three"];
    return `<p class="h2 a-up"><span class="acc">${N(a.unlocked)}</span>${a.total ? ` of ${N(a.total)}` : ""} ${plural(a.unlocked, "achievement")} unlocked.${h.length ? ` ${words[h.length]} that few captains have:` : ""}</p>
    <div class="medals">${h.map((m, i) => `<div class="medal"><div class="mi a-stamp${!m.image && iconOf(m).text ? " has-art" : ""}" style="--d:${500 + i * 550}"><svg viewBox="0 0 60 60"><path class="o" d="M30 2l6 6 8-2 3 8 8 3-2 8 6 6-6 6 2 8-8 3-3 8-8-2-6 6-6-6-8 2-3-8-8-3 2-8-6-6 6-6-2-8 8-3 3-8 8 2Z"/><circle class="in" cx="30" cy="30" r="17"/><path class="st" d="M30 19l3.200 7 7.600.800-5.700 5.100 1.700 7.500L30 35.500l-6.800 3.900 1.700-7.500-5.700-5.100 7.600-.800Z"/></svg>${m.image ? `<img class="art" src="${esc(media(m.image))}" alt="">` : ""}${iconOf({ emoji: m.emoji }).url ? `<img src="${esc(iconOf({ emoji: m.emoji }).url)}" alt="">` : iconOf({ emoji: m.emoji }).text ? `<span>${esc(iconOf({ emoji: m.emoji }).text)}</span>` : ""}</div>
      <div class="a-left" style="--d:${650 + i * 550}"><b>${esc(m.name)}</b><span>${esc(m.desc)}</span>${m.share != null ? `<em>${pct(m.share)}% of players have it</em>` : ""}</div></div>`).join("")}</div>`; } },

{ id: "c-treasures", ch: "opdex", dur: 7000, when: d => d.community && d.community.treasuresCreated > 0,
  html: d => { const c = d.community, pc = (c.caughtOnSpawn || 0) / c.treasuresCreated * 100;
    return `<p class="h2 a-up">First, the whole fleet. This was everyone's year.</p>
    <p class="big acc a-pop" data-fit style="--d:200;font-size:19cqw">${cnt(c.treasuresCreated, { delay: 300, dur: 2600 })}</p>
    <p class="p a-up" style="--d:600">treasures came into the world in ${d.year}.</p>
    ${c.caughtOnSpawn > 0 ? `<div class="split a-fade" style="--d:1700"><i class="a-growx" style="--pc:${pc.toFixed(1)}%;--d:1800"></i></div>
    <p class="p a-up" style="--d:2000"><b>${N(c.caughtOnSpawn)}</b> of them were caught on a spawn, in the open, first come first served.${d.catches && d.catches.total > 0 ? " Some of them have your name on them." : ""}</p>` : ""}`; } },

{ id: "c-players", ch: "opdex", dur: 6500, when: d => d.community && d.community.totalPlayers > 0 && d.community.newPlayers > 0,
  html: d => { const c = d.community, f = Math.min(1, c.newPlayers / c.totalPlayers);
    return `<p class="h2 a-up">${Math.round(f * 100)}% of the fleet is new this year.</p>
    <svg class="ring" viewBox="0 0 120 120"><circle class="bg" cx="60" cy="60" r="50"/><circle class="fg" cx="60" cy="60" r="50" pathLength="1" stroke-dasharray="${f.toFixed(3)} 1"/>
      <text y="60" x="60" font-size="21">${N(c.newPlayers)}</text><text y="74" x="60" font-size="6.5" style="font-family:var(--body);font-weight:600">new captains</text></svg>
    <p class="p a-up" style="--d:900"><b>${N(c.newPlayers)}</b> of OPDex's ${N(c.totalPlayers)} players caught their first treasure this year.</p>
    ${c.servers > 0 ? `<div class="row a-up" style="--d:1500"><div class="stat" style="flex:0 0 auto"><span class="d acc" style="font-size:15cqw">${cnt(c.servers, { delay: 1500 })}</span></div><p class="p" style="flex:1;padding-bottom:1.4cqw">servers with OPDex on board.</p></div>` : ""}`; } },

/* counted by hand on Discord and typed in the panel: any of the three may be missing */
{ id: "c-events", ch: "opdex", dur: 7500, when: d => d.community && ((d.community.pings || []).length || d.community.bosses > 0 || d.community.botMessages > 0),
  html: d => { const c = d.community, pings = (c.pings || []).filter(p => p && p.count > 0).slice(0, 6), mx = Math.max(1, ...pings.map(p => p.count));
    return `<p class="h2 a-up">And the bell on the main server never stopped ringing.</p>
    ${pings.length ? `<div class="pings">${pings.map((p, i) => `<div class="a-left" style="--d:${300 + i * 170}"><em class="a-growx" style="--pc:${(p.count / mx * 100).toFixed(0)}%;--d:${400 + i * 170}"></em><span>${esc(p.label)}</span><b>${cnt(p.count, { delay: 400 + i * 170, dur: 900 })}</b></div>`).join("")}</div>
    <p class="s a-fade" style="--d:1300">Event pings sent in ${d.year}</p>` : ""}
    <div class="row a-up" style="--d:1700">${c.bosses > 0 ? `<div class="stat"><span class="d acc">${cnt(c.bosses, { delay: 1700 })}</span><span class="s">bosses summoned</span></div>` : ""}
      ${c.botMessages > 0 ? `<div class="stat"><span class="d acc">${cnt(c.botMessages, { delay: 1900, dur: 2000 })}</span><span class="s">messages sent by the bot</span></div>` : ""}</div>`; } },

/* Server life, from the Franky bot: running totals with no dates, so nothing here says "this year" */
{ id: "level", ch: "tavern", dur: 6500, when: d => d.franky && d.franky.level != null,
  html: d => { const f = d.franky, pr = Math.max(.06, Math.min(1, f.xpProgress == null ? .7 : f.xpProgress));
    return `<p class="h2 a-up">Ashore, they know your name.</p>
    <div class="mugrow"><svg class="mug" viewBox="0 0 100 115"><path class="hd" d="M70 40h10a12 12 0 0 1 12 12v16a12 12 0 0 1-12 12H70"/><rect class="body" x="12" y="22" width="60" height="88" rx="8"/>
      <rect class="ale" x="16" y="${(106 - 80 * pr).toFixed(1)}" width="52" height="${(80 * pr).toFixed(1)}" rx="4"/>
      ${[[20, 0], [36, 250], [52, 120], [66, 380]].map(([x, dl]) => `<circle class="foam" cx="${x}" cy="20" r="${x === 36 ? 13 : 10}" style="--d:${1900 + dl}"/>`).join("")}</svg>
      <div style="min-width:0"><p class="s">Level</p><p class="big acc" style="font-size:24cqw">${cnt(f.level, { delay: 500, dur: 1600 })}</p></div></div>
    <p class="p a-up" style="--d:1500">You reached <b>level ${N(f.level)}</b> on the server${f.xp != null ? `, with <b>${N(f.xp)} XP</b> poured into the mug` : ""}.${f.xpProgress != null ? ` ${Math.round(f.xpProgress * 100)}% of the way to the next one.` : ""}</p>`; } },

{ id: "messages", ch: "tavern", dur: 6500, when: d => d.franky && d.franky.messages > 0,
  html: d => `<p class="h2 a-up">You had things to say.</p>
    <div class="bubbles">${[[46, 0], [30, 1], [58, 0], [22, 1], [40, 0], [52, 1]].map(([w, r], i) => `<i class="${r ? "r" : ""}" style="--w:${w}cqw;--d:${250 + i * 230}"></i>`).join("")}</div>
    <p class="big" data-fit style="font-size:23cqw">${cnt(d.franky.messages, { delay: 900, dur: 2200 })}</p>
    <p class="p a-up" style="--d:1700">${plural(d.franky.messages, "message")} sent on the server. The tavern is louder with you in it.</p>` },

{ id: "quiz", ch: "tavern", dur: 6500, when: d => d.franky && d.franky.quizCorrect > 0,
  html: d => `<p class="h2 a-up">And when the quiz came up, you knew.</p>
    <div class="quiz">${Array.from({ length: 12 }, (_, i) => `<div style="--d:${500 + ((i * 7) % 12) * 150}"><b>?</b><i>&#10003;</i></div>`).join("")}</div>
    <div class="row"><p class="big acc" style="font-size:17cqw">${cnt(d.franky.quizCorrect, { delay: 700, dur: 1900 })}</p><p class="h2 a-up" style="--d:900;padding-bottom:1.6cqw;flex:1;min-width:0">right ${plural(d.franky.quizCorrect, "answer")}</p></div>
    <p class="p a-up" style="--d:2200">Quiz questions you got right on the server. Somebody has been paying attention.</p>` },

{ id: "traits", ch: "title", dur: 6500, when: d => d.title && (d.title.traits || []).length,
  html: d => `<p class="h1 a-up">The sea keeps score.</p>
    <p class="p a-up" style="--d:300">Everything you did this year, weighed on ${["", "one scale", "two scales", "three scales", "four scales"][d.title.traits.length] || "a few scales"}.</p>
    <div class="traits">${d.title.traits.slice(0, 5).map((t, i) => { const v = Math.max(0, Math.min(100, Math.round(t.value)));
      return `<div class="a-up" style="--d:${700 + i * 300}"><p><span>${esc(t.label)}</span><b>${cnt(v, { delay: 800 + i * 300, dur: 1000 })}</b></p><div class="bar"><i class="a-growx" style="--pc:${v}%;--d:${800 + i * 300};background:var(--acc)"></i></div></div>`; }).join("")}</div>
    <p class="h2 acc a-fade" style="--d:2600">It has a name for captains like you.</p>` },

{ id: "title", ch: "title", dur: 9000, cls: "s-title", theme: d => "r-" + d.title.rarity, when: d => d.title,
  html: d => { const t = d.title; let k = 0;
    return `<div class="fx">${["epic","legendary","mythic"].includes(t.rarity) ? Array.from({ length: t.rarity === "mythic" ? 16 : 9 }, (_, i) => `<span class="spark" style="left:${(i * 53 + 7) % 92}%;top:${(i * 31 + 9) % 70 + 8}%;--d:${i * 210}"></span>`).join("") : ""}</div>
    <p class="p a-fade">Captain${d.player.name ? " " + esc(d.player.name) : ""}, in ${d.year} you were</p>
    <div class="shake"><svg class="emblem" viewBox="0 0 100 100"><circle cx="50" cy="50" r="45" fill="none" stroke="currentColor" stroke-width="4"/><circle cx="50" cy="50" r="37" fill="none" stroke="currentColor" stroke-width="1.5" stroke-dasharray="2 5"/><path fill="currentColor" d="M50 10 57 43 90 50 57 57 50 90 43 57 10 50 43 43Z"/><path fill="currentColor" opacity=".55" d="M50 50 72 28 60 50 72 72 50 60 28 72 40 50 28 28Z"/><circle cx="50" cy="50" r="5" fill="var(--bg)"/></svg></div>
    <span class="rar a-stamp" style="--d:1100">${RARITY_LABEL[t.rarity]} title</span>
    <h2 class="tname" aria-label="${esc(t.name)}">${titleLines(t.name).map(w => `<span data-fit>${w.split("").map(c => `<i style="--d:${1500 + (k++) * 60}">${esc(c)}</i>`).join("")}</span>`).join("")}</h2>
    ${t.reason ? `<p class="p a-up" style="--d:2700">${esc(t.reason)}</p>` : ""}
    ${t.share != null ? `<p class="s a-fade" style="--d:3200"><b>${pct(t.share)}%</b> of players earned this title.</p>` : ""}`; } },

{ id: "recap", ch: "title", dur: 0, cls: "s-recap", theme: d => "r-" + d.title.rarity, when: d => d.title,
  html: d => `<p class="h2 a-up">Your ${d.year}, on one card</p>
    <canvas class="cv a-pop" style="--d:200" id="recap" width="1600" height="900" aria-label="Recap card"></canvas>
    <div class="seg" data-nonav><button data-fmt="wide" aria-pressed="true">Discord, wide</button><button data-fmt="tall" aria-pressed="false">Story, tall</button></div>
    <div class="btns" data-nonav><button class="btn main" id="save">Save image</button><button class="btn" id="replay">Replay</button></div>
    <p class="s a-fade" style="--d:900">Post it in your server and see who earned what.</p>`,
  enter: el => {
    const cv = $("#recap", el); let fmt = cv.classList.contains("tall") ? "tall" : "wide";
    const paint = () => { cv.classList.toggle("tall", fmt === "tall"); drawRecap(cv, fmt); };
    paint(); if (document.fonts && document.fonts.ready) document.fonts.ready.then(paint);
    $$(".seg button", el).forEach(b => b.onclick = () => { fmt = b.dataset.fmt; $$(".seg button", el).forEach(x => x.setAttribute("aria-pressed", x === b)); paint(); });
    $("#replay", el).onclick = () => go(0);
    $("#save", el).onclick = e => {
      const btn = e.currentTarget;
      try {
        cv.toBlob(blob => {
          if (!blob) { toast("The image could not be made"); return; }
          const a = document.createElement("a"); a.href = URL.createObjectURL(blob);
          a.download = `opdex-wrapped-${D.year}-${fmt}.png`; document.body.appendChild(a); a.click(); a.remove();
          setTimeout(() => URL.revokeObjectURL(a.href), 4000);
          btn.textContent = "Image saved"; setTimeout(() => btn.textContent = "Save image", 2200);
        }, "image/png");
      } catch (err) { toast("The image could not be made"); }
    };
  } }
];

/* ---------- recap card (canvas) ---------- */
const DISPLAY = "'Dela Gothic One','Arial Black',Impact,sans-serif", BODY = "'Bricolage Grotesque','Segoe UI',system-ui,sans-serif";
const RAR = {
  common: { bg: "#39425E", ink: "#F6EFE0", acc: "#C9D2DC", deep: "#232A40" },
  rare: { bg: "#0F4C9C", ink: "#F6EFE0", acc: "#6FD3FF", deep: "#082C60" },
  epic: { bg: "#4A1A8C", ink: "#F6EFE0", acc: "#D59BFF", deep: "#2A0C55" },
  legendary: { bg: "#B3260F", ink: "#FFF4D6", acc: "#FFC93C", deep: "#6E1206" },
  mythic: { bg: "#07081C", ink: "#FFFFFF", acc: "#7CF5E6", deep: "#000000" }
};
function recapStats(d) {
  const s = [];
  if (d.catches && d.catches.total > 0) s.push([N(d.catches.total), "treasures caught"]);
  if (d.rank && d.rank.percentile >= 1) s.push(["Top " + Math.round(d.rank.percentile) + "%", "of all catchers"]);
  if (d.rarest && d.rarest.treasure) s.push([d.rarest.treasure.name, "rarest catch"]);
  if (d.daily && d.daily.bestStreak > 0) s.push([d.daily.bestStreak + (d.daily.bestStreak === 1 ? " day" : " days"), "best /daily streak"]);
  if (d.battles && d.battles.wins + d.battles.losses > 0) s.push([Math.round(d.battles.wins / (d.battles.wins + d.battles.losses) * 100) + "%", "battle win rate"]);
  if (d.trades && d.trades.total > 0) s.push([N(d.trades.total), "trades made"]);
  if (d.dex && d.dex.total > 0) s.push([Math.round(d.dex.owned / d.dex.total * 100) + "%", "of the dex collected"]);
  if (d.franky && d.franky.level != null) s.push(["Level " + d.franky.level, "on the server"]);
  if (d.berries && d.berries.earned > 0) s.push([short(d.berries.earned), "berries earned"]);
  if (d.trades && d.trades.giftsSent > 0) s.push([N(d.trades.giftsSent), "gifts sent"]);
  return s.slice(0, 6);
}
function drawRecap(cv, fmt) {
  const d = D, th = RAR[d.title.rarity] || RAR.common, wide = fmt !== "tall", who = d.player.name || "Captain";
  const W = wide ? 1600 : 1080, H = wide ? 900 : 1920;
  cv.width = W; cv.height = H;
  const c = cv.getContext("2d");
  const fit = (txt, maxW, size, font, min = 18) => { do { c.font = `${size}px ${font}`; if (c.measureText(txt).width <= maxW) break; size -= 2; } while (size > min); return size; };
  c.fillStyle = th.bg; c.fillRect(0, 0, W, H);
  /* rays behind the title */
  const cx = wide ? 400 : W / 2, cy = wide ? 430 : 620, R = wide ? 900 : 1100;
  if (d.title.rarity !== "common") {
    const n = 20, cols = d.title.rarity === "mythic" ? ["#7CF5E6", "#FF7AD9", "#FFE066"] : [th.acc];
    for (let i = 0; i < n; i++) {
      const a = i / n * Math.PI * 2; c.beginPath(); c.moveTo(cx, cy); c.arc(cx, cy, R, a, a + Math.PI / n * .7); c.closePath();
      const g = c.createRadialGradient(cx, cy, 60, cx, cy, R * .85); g.addColorStop(0, cols[i % cols.length] + "66"); g.addColorStop(1, cols[i % cols.length] + "00");
      c.fillStyle = g; c.fill();
    }
  }
  /* sea */
  const wave = (y, amp, per, col, off) => { c.beginPath(); c.moveTo(0, H); c.lineTo(0, y); for (let x = -off; x < W + per; x += per) c.quadraticCurveTo(x + per / 2, y + amp, x + per, y); c.lineTo(W, H); c.closePath(); c.fillStyle = col; c.fill(); };
  const seaY = H - (wide ? 150 : 230);
  wave(seaY, 44, 150, mix(th.bg, th.ink, .2), 0);
  /* ship */
  if (shipArt.safe) {
    const hh = wide ? 190 : 210, ww = hh * shipArt.img.naturalWidth / shipArt.img.naturalHeight, x = W - ww - (wide ? 120 : 90), y = seaY - hh + (wide ? 62 : 120);
    c.save(); if (shipArt.flip) { c.translate(x + ww, y); c.scale(-1, 1); } else c.translate(x, y);
    c.drawImage(shipArt.img, 0, 0, ww, hh); c.restore();
  } else {
    c.save(); const sc = wide ? 2.1 : 2.2; c.translate(W - 80 * sc - (wide ? 110 : 90), seaY - 40 * sc + (wide ? 0 : 64)); c.scale(sc, sc); c.rotate(-.05);
    c.fillStyle = th.acc; c.fill(new Path2D("M40 6c13 5 21 15 23 30H40ZM36 12C25 16 18 24 16 36h20ZM40 2l12 4-12 4Z"));
    c.fillStyle = th.ink; c.fill(new Path2D("M37 4h3v38h-3zM6 40h68c-3 12-12 20-26 20H32C19 60 10 52 6 40Z")); c.restore();
  }
  wave(seaY + 46, 40, 120, mix(th.bg, th.deep, .55), 40);
  wave(seaY + 92, 36, 150, th.deep, 90);

  c.textBaseline = "alphabetic"; c.fillStyle = th.ink;
  const pad = wide ? 84 : 80, colW = wide ? 640 : W - 160;
  /* header */
  c.font = `600 ${wide ? 34 : 44}px ${BODY}`; c.fillText(`OPDex Wrapped ${d.year}`, pad, wide ? 110 : 150);
  let s = fit(who, colW, wide ? 58 : 76, DISPLAY); c.fillText(who, pad, wide ? 185 : 250);
  /* rarity pill */
  const lab = RARITY_LABEL[d.title.rarity] + " title"; c.font = `800 ${wide ? 30 : 40}px ${BODY}`;
  const pw = c.measureText(lab).width + (wide ? 56 : 72), ph = wide ? 56 : 72, py = wide ? 290 : 430;
  c.fillStyle = th.acc; rr(c, pad, py, pw, ph, ph / 2); c.fill();
  c.fillStyle = th.bg; c.fillText(lab, pad + (wide ? 28 : 36), py + ph * .68);
  /* title name, on one or two lines */
  const lines = titleLines(d.title.name);
  let ty = py + ph + (wide ? 40 : 60);
  const base = wide ? Math.min(150, 330 / lines.length) : Math.min(190, 480 / lines.length);
  lines.forEach(w => {
    s = fit(w, colW, base, DISPLAY, 40); ty += s * .98;
    c.fillStyle = th.deep; c.fillText(w, pad + s * .06, ty + s * .06);
    if (d.title.rarity === "mythic") { const g = c.createLinearGradient(pad, 0, pad + colW, 0); g.addColorStop(0, "#7CF5E6"); g.addColorStop(.5, "#FFE066"); g.addColorStop(1, "#FF7AD9"); c.fillStyle = g; }
    else c.fillStyle = d.title.rarity === "common" ? th.ink : th.acc;
    c.fillText(w, pad, ty);
  });
  if (d.title.share != null) {
    c.fillStyle = th.ink; c.font = `600 ${wide ? 28 : 38}px ${BODY}`;
    c.fillText(`${pct(d.title.share)}% of players earned it`, pad, ty + (wide ? 56 : 80));
  }

  /* stat tiles */
  const st = recapStats(d), cols = 2, gx = wide ? 28 : 32, gy = wide ? 26 : 28;
  const x0 = wide ? 800 : pad, y0 = wide ? 92 : ty + 170, gw = wide ? W - 800 - pad : W - pad * 2;
  const tw = (gw - gx) / cols, thh = 190;
  st.forEach((p, i) => {
    const x = x0 + (i % cols) * (tw + gx), y = y0 + Math.floor(i / cols) * (thh + gy);
    c.fillStyle = th.deep; rr(c, x + 12, y + 12, tw, thh, 26); c.fill();
    c.fillStyle = th.ink; rr(c, x, y, tw, thh, 26); c.fill();
    c.fillStyle = th.bg;
    const vs = fit(p[0], tw - 60, wide ? 74 : 80, DISPLAY, 20); c.fillText(p[0], x + 28, y + thh * .56 + vs * .12);
    c.font = `600 ${wide ? 28 : 32}px ${BODY}`; c.fillText(p[1], x + 30, y + thh - 30);
  });
  /* footer */
  c.fillStyle = th.ink; c.font = `600 ${wide ? 26 : 34}px ${BODY}`;
  c.fillText("Get yours with /wrapped", pad, H - (wide ? 34 : 50));
}
function rr(c, x, y, w, h, r) { c.beginPath(); c.moveTo(x + r, y); c.arcTo(x + w, y, x + w, y + h, r); c.arcTo(x + w, y + h, x, y + h, r); c.arcTo(x, y + h, x, y, r); c.arcTo(x, y, x + w, y, r); c.closePath(); }
function mix(a, b, t) { const p = h => [1, 3, 5].map(i => parseInt(h.slice(i, i + 2), 16)); const A = p(a), B = p(b); return "#" + A.map((v, i) => Math.round(v + (B[i] - v) * t).toString(16).padStart(2, "0")).join(""); }

/* ---------- build ---------- */
const stage = $("#stage"), wrap = $("#screens"), curtain = $("#curtain");
if (RM) stage.classList.add("rm");

/* Arts come from the media of the panel and some may be gone: a treasure card then keeps its drawn icon,
   the two fighters step aside, the crew flag keeps its drawn mark. `load` and `error` do not bubble: capture. */
wrap.addEventListener("load", e => {
  const t = e.target;
  if (t.tagName === "IMG" && (t.parentElement.classList.contains("tc-art") || t.parentElement.classList.contains("mi"))) t.parentElement.classList.add("has-art");
  else if (t.tagName === "image" && t.previousElementSibling) t.previousElementSibling.style.display = "none";
}, true);
wrap.addEventListener("error", e => {
  const t = e.target;
  if (t.tagName === "IMG" && t.closest(".clash")) t.style.visibility = "hidden";
  else if (t.tagName === "IMG" || t.tagName === "image") {
    const box = t.parentElement; t.remove();
    /* an achievement whose thumbnail is gone falls back on its emoji, then on the drawn medal */
    if (box.classList.contains("mi")) box.classList.toggle("has-art", !!box.querySelector("span") || [...box.querySelectorAll("img")].some(i => i.complete && i.naturalWidth));
  }
}, true);

/* ---------- ship art: the drawn ship sails until the art has loaded, and stays if it never does ---------- */
const shipArt = { img: null, safe: false, flip: false };
const shipBox = $(".ship");
function redrawRecap() { const rc = $("#recap"); if (rc && cur >= 0 && S[cur].id === "recap") drawRecap(rc, rc.classList.contains("tall") ? "tall" : "wide"); }
function setShip(sh) {
  const src = sh && media(sh.image); if (!src) return;
  const im = new Image();
  im.onload = () => {
    if (!im.naturalWidth || !im.naturalHeight) return;
    shipBox.style.setProperty("--sw", (15.3 * Math.sqrt(im.naturalWidth / im.naturalHeight)).toFixed(2)); shipBox.innerHTML = ""; im.alt = ""; shipBox.appendChild(im); shipBox.classList.add("art");
    shipArt.flip = sh.facing === "left"; shipBox.classList.toggle("flip", shipArt.flip); shipArt.img = im;
    /* an image the browser treats as foreign would taint the canvas and block the PNG export: test first */
    try { const t = document.createElement("canvas"); t.width = t.height = 2; t.getContext("2d").drawImage(im, 0, 0, 2, 2); t.toDataURL(); shipArt.safe = true; } catch (e) { shipArt.safe = false; }
    redrawRecap();
  };
  im.src = src;
}

/* ---------- music: nothing is fetched before the first tap or key press ---------- */
const sound = { el: null, on: true, started: false, broken: false };
const soundBtn = $("#soundbtn"), toastEl = $("#toast"); let toastT = 0;
const toast = msg => { toastEl.textContent = msg; toastEl.classList.add("show"); clearTimeout(toastT); toastT = setTimeout(() => toastEl.classList.remove("show"), 2200); };
const hasMusic = !!(D.music && D.music.src);
if (hasMusic) soundBtn.classList.add("has");
function startMusic() {
  if (!hasMusic || !sound.on) return;
  if (!sound.el) {
    sound.el = new Audio(); sound.el.loop = true; sound.el.preload = "auto";
    sound.el.volume = D.music.volume == null ? .6 : D.music.volume;
    sound.el.addEventListener("error", () => { soundBtn.classList.add("nosrc"); sound.broken = true; });
    sound.el.src = media(D.music.src);
  }
  if (sound.broken || document.hidden) return;
  const pr = sound.el.play(); if (pr && pr.then) pr.then(() => sound.started = true).catch(() => {});
}
soundBtn.addEventListener("click", () => {
  if (sound.broken) { toast("The music could not be loaded"); return; }
  sound.on = !sound.on; soundBtn.setAttribute("aria-pressed", sound.on);
  if (sound.on) startMusic(); else if (sound.el) sound.el.pause();
});
/* browsers only allow sound after a gesture: the first tap or key press anywhere starts it */
addEventListener("pointerdown", e => { if (!e.target.closest("#soundbtn")) startMusic(); }, true);
addEventListener("keydown", () => startMusic(), true);
document.addEventListener("visibilitychange", () => {
  if (!sound.el) return;
  if (document.hidden) sound.el.pause(); else if (sound.on && sound.started) startMusic();
});

const rank = id => { const i = ORDER.indexOf(id); return i < 0 ? 999 : i; };
const S = SCREENS.filter(s => { try { return !!s.when(D); } catch (e) { return false; } }).sort((a, b) => rank(a.id) - rank(b.id));
S.forEach(s => {
  const el = document.createElement("section");
  el.className = "scr s-" + s.id + (s.cls ? " " + s.cls : "");
  el.setAttribute("aria-hidden", "true");
  try { el.innerHTML = s.html(D) + (s.src ? sinceNote(D[s.src]) : ""); } catch (e) { console.warn("Wrapped: screen skipped", s.id, e); s.broken = true; }
  if (s.id === "title") el.dataset.rarity = D.title.rarity;
  s.el = el; wrap.appendChild(el);
});
for (let i = S.length - 1; i >= 0; i--) if (S[i].broken) { S[i].el.remove(); S.splice(i, 1); }
if (!S.length) return;
const chapters = [...new Set(S.map(s => s.ch))];
$("#bars").innerHTML = chapters.map(c => `<i style="flex:${S.filter(s => s.ch === c).length}"><b></b></i>`).join("");
const barEls = $$("#bars b");

/* ---------- tweens (pause-aware) ---------- */
const ease = p => 1 - Math.pow(1 - p, 3);
let tweens = [];
function tween(delay, dur, fn) { if (RM) { fn(1); return; } fn(0); tweens.push({ t: -delay, dur, fn }); }
function runCounters(el) {
  $$("[data-count]", el).forEach(n => {
    const to = +n.dataset.count, dec = +n.dataset.dec, sh = n.hasAttribute("data-short");
    const suffix = n.textContent.replace(/^[\d.,KM]+/, "");
    tween(+n.dataset.delay, +n.dataset.dur, p => { const v = to * p; n.textContent = (sh ? (p < 1 ? short(Math.round(v)) : short(to)) : N(v, dec)) + suffix; });
  });
}
function fitAll(el) {
  $$("[data-fit]", el).forEach(n => {
    n.style.fontSize = ""; const box = n.parentElement.classList.contains("tname") ? n.parentElement : n;
    const max = box.clientWidth; if (!max) return;
    let fs = parseFloat(getComputedStyle(n).fontSize), g = 0;
    while (n.scrollWidth > max + 1 && fs > 10 && g++ < 60) { fs *= .95; n.style.fontSize = fs + "px"; }
  });
}

/* ---------- navigation ---------- */
let cur = -1, target = -1, elapsed = 0, paused = false, held = false, busy = false, swapT = 0;
function show(i) {
  if (cur >= 0) { S[cur].el.classList.remove("on"); S[cur].el.setAttribute("aria-hidden", "true"); }
  cur = i; const s = S[i]; tweens = []; elapsed = 0; busy = false;
  stage.dataset.theme = s.theme ? s.theme(D) : s.ch;
  s.el.classList.add("on"); s.el.setAttribute("aria-hidden", "false");
  void s.el.offsetWidth;
  fitAll(s.el); runCounters(s.el);
  if (s.id === "battles") { const t = $(".tug", s.el); t.classList.remove("go"); void t.offsetWidth; t.classList.add("go"); }
  if (s.enter) s.enter(s.el, D);
  $("#chname").textContent = CH[s.ch];
  $("#count").textContent = (i + 1) + " / " + S.length;
  stage.style.setProperty("--p", S.length > 1 ? i / (S.length - 1) : 0);
  paintBars(0);
}
function paintBars(p) {
  const s = S[cur], ci = chapters.indexOf(s.ch), inCh = S.filter(x => x.ch === s.ch), k = inCh.indexOf(s);
  barEls.forEach((b, j) => b.style.transform = `scaleX(${j < ci ? 1 : j > ci ? 0 : (k + p) / inCh.length})`);
}
function go(i) {
  i = Math.max(0, Math.min(S.length - 1, i));
  if (i === (busy ? target : cur)) return;
  clearTimeout(swapT); target = i;
  const chChange = cur >= 0 && S[i].ch !== S[cur].ch;
  if (chChange && !RM) {
    busy = true;
    curtain.dataset.theme = S[i].ch;
    $("small", curtain).textContent = "Chapter " + (chapters.indexOf(S[i].ch) + 1) + " of " + chapters.length;
    $("strong", curtain).textContent = CH[S[i].ch];
    curtain.classList.remove("run"); void curtain.offsetWidth; curtain.classList.add("run");
    swapT = setTimeout(() => show(i), 560);
  } else { curtain.classList.remove("run"); show(i); }
}
const next = () => go((busy ? target : cur) + 1), prev = () => go((busy ? target : cur) - 1);
function setPaused(v) { paused = v; stage.classList.toggle("paused", v); }

let last = performance.now();
function frame(t) {
  const dt = Math.min(1000, t - last); last = t;   /* cap: a tab coming back from the background does not skip a screen */
  if (!paused && !busy && cur >= 0) {
    elapsed += dt;
    if (tweens.length) tweens = tweens.filter(tw => { tw.t += dt; if (tw.t < 0) return true; const p = Math.min(1, tw.t / tw.dur); tw.fn(ease(p)); return p < 1; });
    const dur = S[cur].dur;
    if (dur && AUTO) { paintBars(Math.min(1, elapsed / dur)); if (elapsed >= dur) next(); }
    else paintBars(dur ? Math.min(1, elapsed / dur) : 1);
  }
  requestAnimationFrame(frame);
}

/* ---------- input: tap, hold, swipe, keys ---------- */
let pd = null, holdT = 0;
stage.addEventListener("pointerdown", e => {
  if (e.target.closest("[data-nonav]") || e.button > 0) return;
  pd = { x: e.clientX, y: e.clientY, id: e.pointerId };
  holdT = setTimeout(() => { held = true; setPaused(true); }, 240);
});
const up = e => {
  if (!pd) return; clearTimeout(holdT);
  const dx = e.clientX - pd.x, dy = e.clientY - pd.y; pd = null;
  const swipe = Math.abs(dx) > 36 && Math.abs(dx) > Math.abs(dy) && e.type !== "pointercancel";
  if (held) { held = false; setPaused(false); if (!swipe) return; }
  if (e.type === "pointercancel") return;
  if (swipe) { if (paused) setPaused(false); dx < 0 ? next() : prev(); return; }
  if (paused) { setPaused(false); return; }
  if (Math.abs(dy) > 36) return;
  const r = stage.getBoundingClientRect();
  (e.clientX - r.left) < r.width * .32 ? prev() : next();
};
stage.addEventListener("pointerup", up); stage.addEventListener("pointercancel", up);
stage.addEventListener("pointerleave", e => { if (pd && e.pointerType === "mouse") up(e); });
stage.addEventListener("contextmenu", e => e.preventDefault());
$("#pausebtn").addEventListener("click", () => setPaused(!paused));
$(".side.prev").addEventListener("click", prev); $(".side.next").addEventListener("click", next);
addEventListener("keydown", e => {
  if (e.target.closest && e.target.closest("button") && (e.key === " " || e.key === "Enter")) return;
  if (e.key === "ArrowRight") next(); else if (e.key === "ArrowLeft") prev();
  else if (e.key === " ") { e.preventDefault(); setPaused(!paused); }
  else if (e.key === "Home") go(0); else if (e.key === "End") go(S.length - 1);
});
addEventListener("resize", () => { if (cur >= 0) fitAll(S[cur].el); });
if (document.fonts && document.fonts.ready) document.fonts.ready.then(() => { if (cur >= 0) fitAll(S[cur].el); });

setShip(D.ship);
show(0);
requestAnimationFrame(frame);
})();
