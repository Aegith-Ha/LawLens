# LawLens

## 코드 구조

- 폴더 구조 · 의존 방향 · 규칙은 `STRUCTURE.md`를 따른다. 새 API 기능은 `src/lawlens/features/<기능>/`, 배치는 `src/lawlens/batch/`, 둘이 같이 쓰는 인프라 연결은 `src/lawlens/core/`에 둔다.
- 검색 프롬프트(`features/search/prompts/*.md`)는 글자 하나만 바뀌어도 평가의 LLM 응답 저장본을 못 쓰고 새로 호출(유료)한다. 의도한 변경이 아니면 건드리지 않는다.

## 인프라 (Milvus · PostgreSQL)

- Milvus와 PostgreSQL은 원격 서버에서 동작한다. 접속 주소는 `.env`의 `MILVUS_URI`, `DATABASE_URL`에 있다.
- 이 PC에서 Docker를 시작하지 않는다. `docker compose up`, `docker start`, `docker compose restart` 등 컨테이너를 켜거나 다시 띄우는 명령은 실행하지 않는다.
- 연결이 안 되면 Docker로 해결하려 하지 말고, 어떤 연결(Milvus / PostgreSQL)이 어떤 오류로 실패했는지 사용자에게 알린다.
- README의 `docker compose up -d` 안내는 인프라를 새로 구성할 때만 쓰는 절차다.
