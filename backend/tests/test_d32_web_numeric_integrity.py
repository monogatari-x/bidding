from lxml import html
from app.services.research_tools import _lines_from, extract_main_text


def test_inline_numeric_nodes_and_repeated_values_are_preserved():
    node = html.fromstring('<article><p>财政收入<span>4</span>亿元，'
                          '地区生产总值<span>82.</span><b>2</b>亿元。</p>'
                          '<p>城镇收入<span>35742</span>元，增长<span>5.1</span>%。</p>'
                          '<p>农村收入<span>15154</span>元，增长<span>5.1</span>%。</p>'
                          '<table><tr><td>3</td><td>4</td></tr></table></article>')
    lines = _lines_from(node)
    assert '财政收入4亿元，地区生产总值82.2亿元。' in lines
    assert sum('5.1%' in line for line in lines) == 2
    assert lines[-2:] == ['3', '4']  # 不把两个表格单元拼成34。


def test_extraction_preserves_single_digit_fiscal_data_in_article():
    body = '<html><head><title>县情</title></head><body><article><p>'
    body += '2024年财政收入<span>4</span>亿元，地区生产总值<span>82.2</span>亿元。'
    body += '特色农业持续发展，城乡居民收入稳步增长。' * 20
    body += '</p></article></body></html>'
    extracted = extract_main_text(body.encode('utf-8'), 'text/html; charset=utf-8')
    assert '财政收入4亿元' in extracted['text']
    assert '地区生产总值82.2亿元' in extracted['text']
