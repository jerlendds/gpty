"""Display the thinking summaries and progress messages supplied by the server."""
from __future__ import annotations


def content_text(content):
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return '\n\n'.join(text for item in content if (text := content_text(item)))
    if not isinstance(content, dict):
        return ''
    # Different response versions use parts, thoughts, or a recap content field.
    for key in ('parts', 'thoughts', 'content', 'text', 'summary'):
        if key in content:
            text = content_text(content[key])
            title = content.get('title')
            return f'{title}\n{text}' if isinstance(title, str) and title else text
    return ''


def message_entry(message):
    if not isinstance(message, dict):
        return None
    metadata = message.get('metadata') or {}
    if metadata.get('is_visually_hidden_from_conversation'):
        return None
    author = message.get('author') or {}
    role = author.get('role')
    if role not in ('user', 'assistant', 'tool'):
        return None
    content = message.get('content') or {}
    kind = content.get('content_type') if isinstance(content, dict) else None
    channel = message.get('channel')
    text = content_text(content)
    thinking = channel in ('analysis', 'commentary', 'justify', 'confidence') or kind in (
        'thoughts', 'reasoning_recap', 'reasoning_summary')
    label = role
    if thinking:
        label = 'Progress' if channel == 'commentary' else 'Thinking'
        duration = metadata.get('finished_duration_sec')
        if isinstance(duration, (int, float)) and not isinstance(duration, bool):
            label += f' · worked for {duration:g}s'
    elif role == 'tool':
        label = 'Tool' + (f' · {author["name"]}' if author.get('name') else '')
    if not text:
        if thinking:
            text = 'No summary text was returned.'
        elif isinstance(content, dict) and content.get('parts'):
            text = '[Attachment]'
        else:
            return None
    return {'label': label, 'text': text, 'message_id': message.get('id'),
            'channel': channel, 'content_type': kind, 'is_trace': thinking or role == 'tool'}


def traces(messages):
    return [entry for message in messages if (entry := message_entry(message)) and entry['is_trace']]


def reply_text(messages, final_text):
    entries = [entry for message in messages if (entry := message_entry(message))
               and message.get('author', {}).get('role') != 'user']
    if not any(entry['is_trace'] for entry in entries):
        return final_text
    return '\n\n'.join(f'**{entry["label"]}**\n\n{entry["text"]}' if entry['is_trace']
                        else entry['text'] for entry in entries)
