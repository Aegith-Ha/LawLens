"""법률 질의 에이전트 (Phase 3): Claude Code CLI 가 도구를 여러 번 부르며 조사하고 답한다.

- tools.py: 도구 (법령 검색 · 조문 보기 · 연결 조문 따라가기), 실행마다 조문 [번호] 매기기
- mcp.py: 도구를 MCP 로 내보내는 POST /mcp (에이전트 CLI 가 붙는 곳)
- loop.py: claude -p 실행 · 진행 이벤트 · 인용 검증
- router.py: POST /api/agent (NDJSON 스트림)

답변 기능(features/answer)의 인용 검증 · 대화 형식을 그대로 쓴다.
"""
