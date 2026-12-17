"""답변 기능의 의존성. 검색 서비스(모델 · Milvus)는 검색 기능의 것을 같이 쓴다."""

from functools import lru_cache

from lawlens.core.config import get_settings
from lawlens.features.answer.service import AnswerService
from lawlens.features.search.deps import get_search_service

# 답변은 근거가 길어 재정렬보다 오래 걸린다 (claude-code:* 일 때 CLI 제한 시간, 초)
_TIMEOUT = 180


@lru_cache
def get_answer_service() -> AnswerService:
    from lawlens.core.llm import get_llm, make_llm

    s = get_settings()
    llm = make_llm(s.answer_model, timeout=_TIMEOUT) if s.answer_model else get_llm()
    return AnswerService(get_search_service(), llm, n_search=s.answer_sources)
