"""仅从显式岗位—上级关系表绘图，不推断人员或组织关系。"""
import logging
from io import BytesIO

from PIL import Image, ImageDraw, ImageFont

from app.services import fonts

logger = logging.getLogger(__name__)


def validate_org_table(block):
    """Validate relations without fonts or image rendering, before storing prose."""
    headers = block.get('headers') or []
    if '岗位' not in headers or '上级岗位' not in headers:
        return None
    role_col, parent_col = headers.index('岗位'), headers.index('上级岗位')
    roles = {}
    for row in block.get('rows') or []:
        if not isinstance(row, list) or len(row) <= max(role_col, parent_col):
            raise ValueError('组织关系表行缺少岗位或上级岗位')
        role, parent = str(row[role_col]).strip(), str(row[parent_col]).strip()
        if not role or role in roles:
            raise ValueError('组织关系岗位为空或重复')
        roles[role] = '' if parent in ('无', '—', '-', '') else parent
    if not roles or len(roles) > 24:
        raise ValueError('组织关系表应包含1至24个岗位')
    depths = {}
    def depth(role, trail=()):
        if role in trail:
            raise ValueError('组织关系存在循环')
        parent = roles[role]
        if parent and parent not in roles:
            raise ValueError('上级岗位未列入组织关系表')
        value = depth(parent, trail + (role,)) + 1 if parent else 0
        depths[role] = value
        return value
    for role in roles:
        depth(role)
    return roles, depths


def layout_org(roles, depths):
    """Lay out a forest with separate parent connectors, never a shared left bus."""
    children = {role: [] for role in roles}
    roots = []
    for role, parent in roles.items():
        (children[parent] if parent else roots).append(role)
    leaves = [role for role in roles if not children[role]]
    width = 1120
    positions, routes = {}, []
    if len(leaves) <= 4 and max(depths.values()) <= 4:
        next_leaf = 0
        def place(role):
            nonlocal next_leaf
            if not children[role]:
                x = (next_leaf + .5) * width / len(leaves)
                next_leaf += 1
                span = (x, x)
            else:
                spans = [place(child) for child in children[role]]
                span = (spans[0][0], spans[-1][1])
                x = sum(span) / 2
            positions[role] = (int(x), 65 + depths[role] * 150)
            return span
        for root in roots:place(root)
        for role, parent in roles.items():
            if parent:
                x,y=positions[role];px,py=positions[parent]
                mid=(py+y)//2
                routes.append((parent,role,[(px,py+35),(px,mid),(x,mid),(x,y-35)]))
        return width,max(y for _,y in positions.values())+75,positions,routes,'tree'
    # Many leaves or a deep chain: an indented tree keeps labels readable at
    # page width instead of compressing dozens of horizontal boxes.
    order=[]
    def walk(role):
        order.append(role)
        for child in children[role]:walk(child)
    for root in roots:walk(root)
    indent=min(120, 650/max(1,max(depths.values())))
    for index,role in enumerate(order):positions[role]=(int(190+depths[role]*indent),65+index*90)
    for role,parent in roles.items():
        if parent:
            x,y=positions[role];px,py=positions[parent]
            routes.append((parent,role,[(px-135,py+35),(px-135,y),(x-150,y)]))
    return width,max(y for _,y in positions.values())+65,positions,routes,'indented'


def render_org_table(block):
    validated = validate_org_table(block)
    if validated is None:
        return None
    roles, depths = validated
    font_path = fonts.find_cjk_font()
    if font_path is None:
        # 无中文字体时返回 None：docx_export 会继续把同一份数据渲染成 Word 表格，
        # 整份导出不得因为一张示意图失败（生产容器曾因此 500）。
        logger.warning('未找到可用的中文字体，组织框图降级为表格输出')
        return None
    width,height,positions,routes,mode=layout_org(roles,depths)
    image = Image.new('RGB', (width, height), 'white')
    draw = ImageDraw.Draw(image)
    font = ImageFont.truetype(str(font_path), 24 if mode=='tree' else 30)
    for _,_,points in routes:
        draw.line(points,fill='#475569',width=3)
    half_width=110 if mode=='tree' else 150
    for role, (x, y) in positions.items():
        draw.rounded_rectangle((x-half_width, y-35, x+half_width, y+35), radius=7, fill='#edf4fa', outline='#334155', width=2)
        label = '\n'.join(role[i:i+8] for i in range(0, len(role), 8))
        if len(role) > 16:
            raise ValueError('组织岗位名称过长，请使用简明岗位名')
        draw.multiline_text((x, y), label, fill='#172235', font=font, anchor='mm', align='center')
    output = BytesIO()
    image.save(output, format='PNG')
    output.seek(0)
    return output
