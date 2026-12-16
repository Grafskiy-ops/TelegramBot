import html


def esc(text: str) -> str:
    """Экранирует текст пользователя для parse_mode=HTML.

    Без этого имя или название файла с символами < > & сломает сообщение.
    """
    return html.escape(text, quote=False)
