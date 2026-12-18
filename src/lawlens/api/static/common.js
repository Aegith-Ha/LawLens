// 사용자 화면(index.html · chat.html)과 관리자 화면(admin.html)이 같이 쓰는 함수
const $ = (id) => document.getElementById(id);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

// 머리글의 검색 모델 상태(#model). 불러오는 중이면 준비될 때까지 다시 확인한다
async function pollModel(onState) {
  try {
    const h = await (await fetch("/health")).json();
    onState?.(h.model);
    const label = { ready: "검색 모델 준비됨", loading: "검색 모델 불러오는 중", error: "검색 모델 오류" }[h.model] || h.model;
    $("model").innerHTML = `<span class="dot ${esc(h.model)}"></span><span>${esc(label)}</span>`;
    if (h.model === "loading") setTimeout(() => pollModel(onState), 3000);
  } catch {
    $("model").innerHTML = '<span class="dot error"></span><span>서버 연결 안 됨</span>';
  }
}

// ── 조문 · 답변 (검색 화면 · 대화 화면) ─────────────────────────────

const fmtDate = (d) => (d ? d.replaceAll("-", ".") : "");
const validity = (a) => `시행 ${fmtDate(a.valid_from) || "?"} ~ ${a.valid_to ? fmtDate(a.valid_to) + " (개정 시행 예정)" : "현행"}`;

// 조문 전체 보기 창(#dlg). mark = 본문 텍스트 → HTML (검색어 강조 등)
async function showArticle(id, mark = esc) {
  const dlg = $("dlg");
  $("dlg-title").textContent = "불러오는 중…";
  $("dlg-crumb").textContent = "";
  $("dlg-body").innerHTML = "";
  dlg.showModal();
  try {
    const res = await fetch("/api/articles/" + encodeURIComponent(id));
    const a = await res.json();
    if (!res.ok) throw new Error(a.detail || res.status);
    const label = a.article_no === "0" ? "본문" : `제${a.article_no.replace("의", "조의").replace(/^(\d+)$/, "$1조")}${a.title ? `(${a.title})` : ""}`;
    $("dlg-title").textContent = `${a.law_name} ${label}`;
    $("dlg-crumb").textContent = a.path || "";
    const rows = [
      ["종류", [a.law_type, a.ministry].filter(Boolean).join(" · ")],
      ["시행", validity(a).replace(/^시행 /, "")],
      ["공포", [fmtDate(a.promulgation_date), a.promulgation_no && `제${a.promulgation_no}호`, a.revision_type].filter(Boolean).join(" · ")],
    ].filter((r) => r[1]);
    $("dlg-body").innerHTML = `<dl class="meta">${rows.map(([k, v]) => `<dt>${k}</dt><dd>${esc(v)}</dd>`).join("")}</dl>
      <div class="body">${mark(a.text)}</div>`;
  } catch (e) {
    $("dlg-title").textContent = "조문을 불러오지 못했습니다";
    $("dlg-body").innerHTML = `<div class="notice err">${esc(e.message || e)}</div>`;
  }
}

const KIND_NAME = { search: "검색 결과", definition: "정의 조항", cited: "인용된 조문", citing: "이 조문을 인용" };

// 답변의 [n] → 누르면 그 근거 조문 전체를 여는 번호 (data-article)
function citeHtml(text, sources) {
  const byN = new Map(sources.map((s) => [s.n, s]));
  return esc(text).replace(/\[(\d+)\]/g, (m, n) => {
    const s = byN.get(Number(n));
    return s ? `<button type="button" class="cite" data-article="${esc(s.article_id)}" title="${esc(s.law_name + " " + s.label)}" aria-label="근거 ${n}: ${esc(s.law_name + " " + s.label)}">${n}</button>` : m;
  });
}

function srcItem(s) {
  return `<li>
    <span class="num">${s.n}</span>
    <button type="button" class="linkbtn" data-article="${esc(s.article_id)}">${esc(s.law_name)} ${esc(s.label)}</button>
    ${s.kind !== "search" ? `<span class="badge">${KIND_NAME[s.kind] || esc(s.kind)}</span>` : ""}
    ${s.valid_to ? `<span class="badge">${fmtDate(s.valid_to)} 개정 시행 예정</span>` : ""}
  </li>`;
}

// ── 대화 기록: 이 브라우저(localStorage)에만 남는다. 서버는 저장하지 않는다 ──
const chatStore = {
  KEY: "lawlens.chats",
  MAX: 50, // 대화 수. 넘거나 저장 공간이 차면 오래된 대화부터 지운다
  all() {
    try { return JSON.parse(localStorage.getItem(this.KEY)) || []; } catch { return []; }
  },
  save(list) {
    let l = [...list].sort((a, b) => b.updated - a.updated).slice(0, this.MAX);
    for (;;) {
      try { localStorage.setItem(this.KEY, JSON.stringify(l)); return true; } catch {
        if (l.length <= 1) return false;
        l = l.slice(0, -1);
      }
    }
  },
  get(id) { return this.all().find((c) => c.id === id); },
  put(c) { c.updated = Date.now(); this.save([...this.all().filter((x) => x.id !== c.id), c]); },
  remove(id) { this.save(this.all().filter((x) => x.id !== id)); },
  create(title) {
    const now = Date.now();
    return { id: now.toString(36) + Math.random().toString(36).slice(2, 6), title: title.slice(0, 60), created: now, updated: now, messages: [] };
  },
};

// 답변 API 결과 → 대화 기록에 남길 도우미 메시지 (근거 본문은 빼서 가볍게. 조문 보기로 다시 연다)
function botMessage(d) {
  const slim = ({ text, ...s }) => s;
  return {
    role: "assistant", content: d.answer, found: d.found, at: Date.now(),
    citations: d.citations.map(slim), sources: d.sources.map(slim),
    invalid_citations: d.invalid_citations || [], search_query: d.search_query || "", took_ms: d.took_ms,
    // 에이전트 답변: 도구를 부른 단계 ("검색: …", "조문 읽기: …")
    ...(d.steps ? { mode: "agent", steps: d.steps.map((s) => s.label), seen: d.seen } : {}),
  };
}
