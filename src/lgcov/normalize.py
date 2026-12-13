"""T085: mask volatile fields in node I/O before L1 compares it.

UUIDs, ISO date-times and provider ids (T213) inside strings, values of well-known id keys, and any
`ignore_paths` (JSON pointers into a node's input/output; `*` matches one key or
index) are replaced with placeholders. T165: a LangChain message is compared by what it
says (`lgcov.messages.fields`). T177: `key_view` is what a recorded step's input is matched on;
it masks less, and reads more of a message. Pure: values in, values out.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass, is_dataclass, replace
from typing import Any, cast

from langchain_core.messages import BaseMessage, convert_to_messages, messages_from_dict

from lgcov.fingerprint import _secret
from lgcov.messages import fields, key_fields

# T300: encode writes `{"langchain_message": {"type", "data"}}`. Load usually decodes that to a
# BaseMessage; when a dict still has this shape (hand-edited JSON, a judge payload), read it as
# the message so `key_view` drops `data.id` the same way `fields` / `key_fields` do.
_SAVED = "langchain_message"

_UUID = re.compile(r"\b[0-9a-fA-F]{8}-(?:[0-9a-fA-F]{4}-){3}[0-9a-fA-F]{12}\b")
# Date plus time (a bare date is usually meaningful, so it is kept).
_TIMESTAMP = re.compile(
    r"\b\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:Z|[+-]\d{2}:?\d{2})?"
)
# T213: how providers start a response, item, call or request id. Such an id can be written into
# text, as when a message list is turned into a string. Anything else: `ignore_paths`.
PROVIDER_ID_PREFIXES = (
    "rs_",
    "fc_",
    "resp_",
    "call_",
    "chatcmpl-",
    "msg_",
    "toolu_",
    "tooluse_",
    "req_",
)
# A prefix at a word's start, then 20 or more letters and digits with a digit or a capital among
# them, and no underscore in it or after it: so a snake_case name or a long word is kept.
_PROVIDER_ID = re.compile(
    rf"\b(?:{'|'.join(map(re.escape, PROVIDER_ID_PREFIXES))})"
    r"(?=[a-z]*[0-9A-Z])[A-Za-z0-9]{20,}(?![A-Za-z0-9_])"
)
# T213b: keys whose value is a blob a provider makes anew on every call: OpenAI's encrypted
# reasoning, Anthropic's thinking signature, Gemini's thought signature. Anything else, such as a
# redacted_thinking block's `data`: `ignore_paths`.
VOLATILE_TEXT_KEYS = ("encrypted_content", "signature", "thought_signature", "thoughtSignature")
_BLOB_CHARS = r"[A-Za-z0-9+/=_-]{40,}"  # base64 or base64url, unbroken: no name or sentence
_BLOB = re.compile(_BLOB_CHARS)
# In text, as when a message list is turned into a string: the quoted key, a colon, and the blob
# as the whole quoted value. The quotes may be escaped, as for JSON inside a string.
_BLOB_IN_TEXT = re.compile(
    rf"""((\\*["'])(?:{"|".join(VOLATILE_TEXT_KEYS)})\2\s*:\s*(\\*["'])){_BLOB_CHARS}(?=\3)"""
)
# Exact names only: business ids such as order_id can be a real regression.
VOLATILE_ID_KEYS = frozenset(
    {"id", "message_id", "request_id", "run_id", "span_id", "tool_call_id", "trace_id"}
)
# T165: a message's tool calls. Their args are the tool's own data, so an `id` there is real.
_TOOL_CALLS = frozenset({"tool_calls", "invalid_tool_calls"})
# T317: OpenAI-style roles and flat LC message types eligible for key_view coercion only.
_MESSAGE_KINDS = frozenset({"human", "user", "ai", "assistant", "system", "tool"})


@dataclass(frozen=True)
class _Mask:
    ids: frozenset[str]  # keys whose values are hidden, at any depth
    in_text: bool  # hide UUIDs, date-times, provider ids and volatile blobs (T213b)
    read: Callable[[BaseMessage], dict[str, object]]  # what counts in a message


_COMPARED = _Mask(VOLATILE_ID_KEYS, True, fields)
# T177: a changed `id`, UUID or date-time can change what a node does, so the key sees them.
_KEY = _Mask(VOLATILE_ID_KEYS - {"id"}, False, key_fields)
_KEY_MASKED = _Mask(VOLATILE_ID_KEYS, True, key_fields)


def _segments(pointer: str) -> tuple[str, ...]:
    return tuple(s.replace("~1", "/").replace("~0", "~") for s in pointer.split("/")[1:])


def _ignored(path: tuple[str, ...], patterns: tuple[tuple[str, ...], ...]) -> bool:
    return any(
        len(p) == len(path) and all(want in ("*", got) for want, got in zip(p, path, strict=True))
        for p in patterns
    )


def _encoded_message(value: dict[object, object]) -> BaseMessage | None:
    """The BaseMessage inside encode's one-key wrapper, or None when it isn't that shape."""
    saved = value.get(_SAVED) if len(value) == 1 else None
    if isinstance(saved, dict) and saved.keys() == {"type", "data"}:
        return messages_from_dict([saved])[0]
    return None


def _message_shaped(value: dict[object, object]) -> BaseMessage | None:
    """A chat message dict for serve matching, or None when coercion would be too broad."""
    if value.get("type") == "tool_call" or "content" not in value:
        return None
    role = value.get("role")
    kind = value.get("type")
    if not (
        (isinstance(role, str) and role in _MESSAGE_KINDS)
        or (isinstance(kind, str) and kind in _MESSAGE_KINDS)
    ):
        return None
    try:
        return convert_to_messages([cast(dict[str, Any], value)])[0]
    except (NotImplementedError, ValueError):
        return None


def _norm(
    value: object,
    path: tuple[str, ...],
    patterns: tuple[tuple[str, ...], ...],
    counts: list[int],
    mask: _Mask,
    keep_ids: bool = False,
) -> object:
    if path and _ignored(path, patterns):
        counts[0] += 1
        return "<ignored>"
    if isinstance(value, dict):
        encoded = _encoded_message(value)
        if encoded is not None:
            value = encoded
        elif mask.read is key_fields:
            shaped = _message_shaped(value)
            if shaped is not None:
                value = shaped
    in_message = isinstance(value, BaseMessage)
    if isinstance(value, BaseMessage):
        value = mask.read(value)
    elif is_dataclass(value) and not isinstance(value, type):
        value = asdict(value)  # as Cassette.body saves it, so a fresh run compares to the recording
    if isinstance(value, dict):
        out: dict[object, object] = {}
        # A LangChain ToolCall in plain state, as in a Send payload: its `id` is a tool_call_id.
        ids = mask.ids | {"id"} if value.get("type") == "tool_call" else mask.ids
        for k, v in value.items():
            if isinstance(k, str) and _secret(k):  # T193 PR 5: the same marker the file stores
                counts[0] += 1
                out[k] = "<redacted>"
                continue
            volatile = (
                not keep_ids and k in ids and isinstance(v, str | int) and not isinstance(v, bool)
            )
            # T213b: in a block the sibling `type` is in sight, so a plain `signature` is hidden
            # only in a thinking block: a webhook's or a commit's signature is real data.
            named = k in VOLATILE_TEXT_KEYS and (
                k != "signature" or value.get("type") == "thinking"
            )
            blob = named and mask.in_text and isinstance(v, str) and _BLOB.fullmatch(v)
            if volatile or (blob and not keep_ids):
                counts[0] += 1
                out[k] = "<id>" if volatile else "<blob>"
            else:
                keep = keep_ids or (in_message and k in _TOOL_CALLS)
                # An `id` in additional_kwargs is a provider's, like the message's own.
                provider = in_message and k == "additional_kwargs"
                inner = replace(mask, ids=VOLATILE_ID_KEYS) if provider else mask
                out[k] = _norm(v, (*path, str(k)), patterns, counts, inner, keep)
        return out
    if isinstance(value, list):
        return [
            _norm(v, (*path, str(i)), patterns, counts, mask, keep_ids) for i, v in enumerate(value)
        ]
    if isinstance(value, str) and mask.in_text:
        no_uuid, n_uuid = _UUID.subn("<uuid>", value)
        no_ts, n_ts = _TIMESTAMP.subn("<timestamp>", no_uuid)
        no_id, n_id = _PROVIDER_ID.subn("<id>", no_ts)
        masked, n_blob = _BLOB_IN_TEXT.subn(r"\1<blob>", no_id)
        counts[0] += n_uuid + n_ts + n_id + n_blob
        return masked
    return value


def redact_secrets(value: object) -> object:
    """A stored value with secret-named keys replaced by ``<redacted>``.

    The name rule is the fingerprint's: a whole word of the key, split on ``_`` and camelCase,
    is ``key``, ``apikey``, ``token``, ``secret``, ``password``, ``passwd``, ``credential``,
    ``credentials`` or ``auth``. ``max_tokens`` and ``author`` stay. The value under that key is
    not kept, and the same walk runs before matching so a redacted input still matches.
    """
    if isinstance(value, dict):
        return {
            k: "<redacted>" if isinstance(k, str) and _secret(k) else redact_secrets(v)
            for k, v in value.items()
        }
    if isinstance(value, list):
        return [redact_secrets(v) for v in value]
    if isinstance(value, tuple):
        return tuple(redact_secrets(v) for v in value)
    return value


def normalize_counted(value: object, ignore_paths: Sequence[str] = ()) -> tuple[object, int]:
    """Like normalize, plus how many leaf values were replaced."""
    counts = [0]
    out = _norm(value, (), tuple(_segments(p) for p in ignore_paths), counts, _COMPARED)
    return out, counts[0]


def normalize(value: object, ignore_paths: Sequence[str] = ()) -> object:
    """`value` with volatile fields masked; `ignore_paths` are JSON pointers like /meta/nonce."""
    return normalize_counted(value, ignore_paths)[0]


def key_view(
    value: object, ignore_paths: Sequence[str] = (), mask_volatile: bool = False
) -> object:
    """`value` as a recorded step's input is matched. `mask_volatile`, from lgcov.yaml's
    `mask_volatile_in_key`, also hides `id`s, UUIDs and date-times in text, as comparing does."""
    mask = _KEY_MASKED if mask_volatile else _KEY
    return _norm(value, (), tuple(_segments(p) for p in ignore_paths), [0], mask)
