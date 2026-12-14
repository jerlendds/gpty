"""Decode the web client's SSE stream, retaining server-provided thinking and tool messages."""
from __future__ import annotations

import copy
import json
from dataclasses import dataclass, field
from typing import Callable, Iterable


class StreamError(RuntimeError):
    pass


class UnsupportedPatch(StreamError):
    pass


class ReplyPending(StreamError):
    def __init__(self, conversation_id, messages, captured):
        super().__init__('Completed stream has no final result yet')
        self.conversation_id = conversation_id
        self.messages = messages
        self.events = captured


def has_asset(value):
    """Generated media can finish on a tool message without final assistant text."""
    if isinstance(value, list):
        return any(has_asset(item) for item in value)
    if isinstance(value, dict):
        if any(value.get(key) for key in ('asset_pointer', 'image_asset_pointer', 'image_url',
                                          'download_url', 'file_id')):
            return True
        return any(has_asset(child) for child in value.values())
    return isinstance(value, str) and value.startswith(('file-service://', 'sediment://', 'sandbox:/'))


def events(lines: Iterable[str]):
    data = []
    for line in lines:
        line = line.rstrip('\r\n')
        if not line:
            if data:
                yield '\n'.join(data)
                data = []
        elif line.startswith('data:'):
            data.append(line[5:].removeprefix(' '))
    if data:
        yield '\n'.join(data)


def patch(document, path, operation, value):
    if operation not in ('add', 'replace', 'remove', 'append', 'patch'):
        raise UnsupportedPatch(f'Unsupported stream patch operation: {operation!r}')
    if not path:
        if operation in ('add', 'replace'):
            return copy.deepcopy(value)
        if operation == 'patch':
            for item in value:
                document = patch(document, item['p'], item['o'], item.get('v'))
            return document
        raise UnsupportedPatch(f'Unsupported root patch operation: {operation!r}')
    keys = [p.replace('~1', '/').replace('~0', '~') for p in path.lstrip('/').split('/')]
    parent = document
    for key in keys[:-1]:
        parent = parent[int(key)] if isinstance(parent, list) else parent[key]
    key = keys[-1]
    if isinstance(parent, list):
        key = len(parent) if key == '-' else int(key)
    if operation == 'remove':
        del parent[key]
    elif operation == 'append':
        current = parent[key]
        if isinstance(current, dict):
            current.update(copy.deepcopy(value))
        elif isinstance(current, list):
            current.extend(copy.deepcopy(value))
        else:
            parent[key] += value
    elif operation == 'add' and isinstance(parent, list):
        parent.insert(key, copy.deepcopy(value))
    elif operation in ('add', 'replace'):
        parent[key] = copy.deepcopy(value)
    elif operation == 'patch':
        parent[key] = patch(parent[key], '', operation, value)
    else:
        raise UnsupportedPatch(f'Unsupported stream patch operation: {operation!r}')
    return document


@dataclass(frozen=True)
class Reply:
    text: str
    conversation_id: str
    message_id: str
    messages: list[dict] = field(default_factory=list)
    events: list = field(default_factory=list)

    @property
    def display_text(self):
        from .transcript import reply_text
        return reply_text(self.messages, self.text)

    @property
    def traces(self):
        from .transcript import traces
        return traces(self.messages)


def read_reply(lines: Iterable[str], on_text: Callable[[str], None] | None = None) -> Reply:
    """on_text is given the whole answer so far, each time it grows."""
    document = {}
    path, operation = '', 'add'
    conversation_id = None
    answers = {}
    messages, captured = {}, []
    complete = False
    needs_snapshot = False
    for raw in events(lines):
        if raw == '[DONE]':
            complete = True
            break
        try:
            event = json.loads(raw)
        except ValueError as exc:
            raise StreamError('Invalid JSON in conversation stream') from exc
        if event == 'v1':
            continue
        captured.append(event)
        if not isinstance(event, dict):
            continue
        if event.get('error') or event.get('type') == 'error':
            raise StreamError('Server reported an error in the conversation stream')
        conversation_id = event.get('conversation_id') or conversation_id
        if event.get('type') == 'message_stream_complete':
            complete = True
        if needs_snapshot:
            # Once a delta is unknown, later deltas cannot safely be applied.
            # Drain the stream and recover this turn from conversation history.
            continue
        if 'v' in event:
            path = event.get('p', path)
            operation = event.get('o', operation)
            try:
                document = patch(document, path, operation, event['v'])
            except UnsupportedPatch:
                needs_snapshot = True
                continue
            except (KeyError, IndexError, TypeError, ValueError) as exc:
                raise StreamError('Malformed v1 conversation patch') from exc
        elif 'message' in event:
            document = event
        else:
            continue
        if not isinstance(document, dict):
            raise StreamError('Invalid conversation stream document')
        if document.get('error'):
            raise StreamError('Server reported an error in the conversation stream')
        conversation_id = document.get('conversation_id') or conversation_id
        message = document.get('message') or {}
        if message.get('id'):
            messages[message['id']] = copy.deepcopy(message)
        if (message.get('author', {}).get('role') == 'assistant'
                and message.get('channel') in (None, 'final')
                and message.get('recipient', 'all') == 'all'
                and message.get('content', {}).get('content_type') == 'text'):
            text = ''.join(p for p in message['content'].get('parts', []) if isinstance(p, str))
            if on_text is not None and text and answers.get(message['id']) != text:
                on_text(text)
            answers[message['id']] = text
    if not complete:
        raise StreamError('Conversation stream ended before completion; do not automatically retry')
    assistants = [m for m in messages.values() if m.get('author', {}).get('role') == 'assistant'
                  and m.get('recipient', 'all') == 'all' and m.get('channel') in (None, 'final')
                  and (m.get('content', {}).get('content_type') == 'text' or has_asset(m))]
    assets = [m for m in messages.values() if m.get('author', {}).get('role') in ('assistant', 'tool')
              and has_asset(m)]
    if not conversation_id:
        raise StreamError('Completed stream did not contain a conversation ID')
    if needs_snapshot:
        raise ReplyPending(conversation_id, list(messages.values()), captured)
    if not assets and not any(text.strip() for text in answers.values()):
        raise ReplyPending(conversation_id, list(messages.values()), captured)
    message_id = next(reversed(answers)) if answers else (assets or assistants)[-1]['id']
    return Reply(answers.get(message_id, ''), conversation_id, message_id,
                 list(messages.values()), captured)
