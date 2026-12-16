"""Local token counts for student chat. Provider usage remains authoritative."""

import tiktoken


def _encoding(model: str) -> tiktoken.Encoding:
    # Only use the two vocabularies installed in the server image. Other compatible
    # providers (including opaque aliases) use o200k_base as an estimate.
    try:
        name = tiktoken.encoding_name_for_model(model.rsplit("/", 1)[-1])
    except KeyError:
        name = "o200k_base"
    return tiktoken.get_encoding("cl100k_base" if name == "cl100k_base" else "o200k_base")


def text_tokens(model: str, text: str) -> int:
    # Student input may contain strings that look like special tokens.
    return len(_encoding(model).encode_ordinary(text))


def chat_tokens(model: str, messages: list[dict]) -> int:
    """Include role, message framing and assistant priming, without HTTP/JSON framing."""
    encoding = _encoding(model)
    return 3 + sum(
        3 + len(encoding.encode_ordinary(msg["role"])) + len(encoding.encode_ordinary(msg["content"]))
        for msg in messages
    )
