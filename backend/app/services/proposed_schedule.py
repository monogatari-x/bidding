"""Validate bidder-proposed relative days without treating them as tender facts."""
import re

HEADERS = ['阶段', '起始日', '结束日', '前置条件', '成果', '责任岗位']


def day(value):
    match = re.fullmatch(r'(?:D\s*([1-9]\d*)|第\s*([1-9]\d*)\s*[日天])', str(value).strip(), re.I)
    return int(next(x for x in match.groups() if x)) if match else None


def duration(evidence):
    values = set()
    for source in evidence:
        for number in re.findall(r'(?:总周期|服务期限|勘察设计周期)[^。\n]{0,60}?(\d+)\s*(?:个)?日历天', source.text or ''):
            values.add(int(number))
    return next(iter(values)) if len(values) == 1 and 1 <= next(iter(values)) <= 3660 else None


def validated(block, evidence):
    """Only a complete typed table may use new relative-day numbers.

    No digits in other cells: an engineering quantity cannot be whitelisted
    merely because it equals a proposed day. This grants no corporate claims.
    """
    if block.get('type') != 'table':return False
    total = duration(evidence)
    if not total or block.get('type') != 'table' or block.get('headers') != HEADERS:
        return False
    if not str(block.get('caption') or '').startswith('拟定阶段进度'):
        return False
    caption = re.sub(rf'{total}\s*(?:日历天|日历日|天|日)', '', str(block.get('caption')))
    if re.search(r'\d', caption):
        return False
    rows = block.get('rows') or []
    if not 3 <= len(rows) <= 12:
        return False
    covered = set()
    for row in rows:
        if not isinstance(row, list) or len(row) != len(HEADERS) or not all(str(cell).strip() for cell in row):
            return False
        if any(re.search(r'\d', str(row[i])) for i in (0, 3, 4, 5)):
            return False
        if not all(day(row[i]) is not None for i in (1, 2)):
            return False
        start, end = day(row[1]), day(row[2])
        if not 1 <= start <= end <= total:
            return False
        covered.update(range(start, end + 1))
    return covered == set(range(1, total + 1))


def validation_message(evidence):
    total = duration(evidence)
    return (f'缺少结构完整且覆盖合同总周期的拟定阶段进度表。headers须严格为{HEADERS}；'
            f'caption以拟定阶段进度开头；起始日/结束日用D加整数，覆盖D1至D{total}，不得超期或留空档；'
            '至少三阶段，其他单元格不放阿拉伯数字或工程参数；每行写前置条件、成果和责任岗位。'
            '这是投标拟安排，不是采购原文中的指定阶段天数，不应冒充原文摘录。')


def reference_spans(text,total):
    """D6 is a relative-day label only in a chapter with a validated plan.

    This exempts positions, not values: an unrelated 6 m quantity remains
    checked even when D6 occurs in the same paragraph.
    """
    if not total:return []
    pattern=r'(?<![A-Za-z\d])D\s*([1-9]\d*)(?![\d.．A-Za-z])(?!\s*(?:米|毫米|厘米|立方|小时|分钟|秒|%|％))'
    return [m.span(1) for m in re.finditer(pattern,text or '') if int(m.group(1))<=total]


PROMPT = ('【拟定阶段进度表】在采购明确的总周期内提出可执行的拟实施安排，明确是投标建议，不称为采购指定节点。'
          '使用caption以“拟定阶段进度”开头的table，headers严格为阶段、起始日、结束日、前置条件、成果、责任岗位；'
          '起始日和结束日用D加正整数，D1为合同约定起算首日，各行覆盖完整总周期、允许合理并行、不超总周期；'
          '图题及其他单元格不用阿拉伯数字。至少列勘察、初设、施工图与成果提交，具体节点按发包人书面通知调整。'
          '将合同约定的发包人内审及规划手续写入施工图前置条件；本方校审、修改与出版要留时间。'
          '外部前置手续未满足时依合同处理实际影响，不写审查批复时间一律不计工期。'
          '这张表的相对天数属于proposed_method，其他段落中的工程量、合同工期及日期仍须真实来源。')
