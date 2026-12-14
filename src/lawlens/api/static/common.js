// 사용자 화면(index.html)과 관리자 화면(admin.html)이 같이 쓰는 함수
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
