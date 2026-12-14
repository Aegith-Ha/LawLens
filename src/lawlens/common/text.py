"""조문 텍스트 정리."""

import re

# <개정 2020. 1. 1.>, [본조신설 2019. 12. 3.], <신설 2015. 7. 24., 2020. 6. 9.> 등
_AMENDMENT_TAG = re.compile(
    r"[<\[]\s*(?:개정|신설|본조신설|전문개정|타법개정|삭제|종전)[^>\]]*[>\]]"
)
_WS = re.compile(r"[ \t　]+")
_BLANK_LINES = re.compile(r"\n{3,}")


def strip_amendment_tags(text: str) -> str:
    return _AMENDMENT_TAG.sub("", text)


def normalize_whitespace(text: str) -> str:
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    lines = [_WS.sub(" ", line).strip() for line in text.split("\n")]
    return _BLANK_LINES.sub("\n\n", "\n".join(lines)).strip()


def clean_article_text(text: str) -> str:
    return normalize_whitespace(strip_amendment_tags(text))


# 예외 메시지에 요청 주소가 통째로 들어갈 수 있어, 화면 · DB 에 내보내기 전에 인증값을 가린다
_SECRETS = [
    (re.compile(r"(?i)\b(OC|api_?key|token|password)=[^&\s'\"]+"), r"\1=***"),
    (re.compile(r"(://[^:/@\s]+):[^@\s]+@"), r"\1:***@"),
]


def mask_secrets(text: str) -> str:
    for pattern, repl in _SECRETS:
        text = pattern.sub(repl, text)
    return text
