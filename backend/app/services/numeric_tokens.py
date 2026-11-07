"""Shared positions of integer figure/table labels, with quantity/unit protection."""
import re

_LABEL = re.compile(
    r'(?:图|表)\s*(\d+(?:[-－—]\d+)*)(?![\d.．:：∶])'
    r'(?!\s*(?:km|mm|cm|m|kg|t|h|s|米|公里|厘米|毫米|万|亿|元|人|台|个|套|组|座|处|项|孔|口|段|幅|次|倍|级|号|年|月|日|天|小时|分钟|秒|度|%|％))',
    re.IGNORECASE)


def internal_label_number_spans(text: str) -> list[tuple[int, int]]:
    return [m.span(1) for m in _LABEL.finditer(text or '')]
