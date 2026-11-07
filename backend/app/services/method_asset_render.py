"""Render frozen method assets; mathematical AST emits editable Office Math."""
from io import BytesIO
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from app.services.method_assets import validate_frozen, validate_graph


def math_node(value):
    if isinstance(value, list):
        nodes = []
        for item in value: nodes.extend(math_node(item))
        return nodes
    if isinstance(value, str):
        run = OxmlElement('m:r'); text = OxmlElement('m:t'); text.text = value; run.append(text)
        return [run]
    if not isinstance(value, dict) or len(value) != 1:
        raise ValueError('Invalid mathematical AST')
    kind, pair = next(iter(value.items()))
    config = {'frac': ('m:f', 'm:num', 'm:den'), 'sup': ('m:sSup', 'm:e', 'm:sup'),
              'sub': ('m:sSub', 'm:e', 'm:sub')}
    if kind not in config or not isinstance(pair, list) or len(pair) != 2:
        raise ValueError('Unsupported mathematical expression')
    tags = config[kind]; node = OxmlElement(tags[0])
    for tag, content in zip(tags[1:], pair):
        child = OxmlElement(tag)
        for item in math_node(content): child.append(item)
        node.append(child)
    return [node]


def append_equation(paragraph, block):
    asset = validate_frozen(block)
    if asset['kind'] != 'formula': raise ValueError('Not a formula')
    equation = OxmlElement('m:oMath')
    for node in math_node(asset['math']): equation.append(node)
    paragraph._p.append(equation)


def render_diagram(block):
    asset = validate_frozen(block)
    font_path = Path('C:/Windows/Fonts/msyh.ttc')
    if not font_path.exists(): raise RuntimeError('Diagram requires a Chinese font')
    font = ImageFont.truetype(str(font_path), 27)
    small = ImageFont.truetype(str(font_path), 23)
    if asset['kind'] == 'flow':
        order = validate_graph(block['nodes'], block['edges']); labels = {n['id']: n['label'] for n in block['nodes']}
        image = Image.new('RGB', (1000, len(order)*118+65), 'white'); draw = ImageDraw.Draw(image)
        positions = {key: (575, 65+i*118) for i,key in enumerate(order)}
        for index, (a,b) in enumerate(block['edges']):
            x,y = positions[a]; tx,ty = positions[b]
            if order.index(b) == order.index(a)+1:
                draw.line([(x,y+36),(tx,ty-45)], fill='#334155', width=3)
                draw.polygon([(tx,ty-36),(tx-7,ty-48),(tx+7,ty-48)], fill='#334155')
            else:
                lane = 240-index*11
                draw.line([(300,y),(lane,y),(lane,ty),(290,ty)],fill='#334155',width=3)
                draw.polygon([(300,ty),(287,ty-7),(287,ty+7)],fill='#334155')
        for key,(x,y) in positions.items():
            draw.rounded_rectangle((300,y-36,850,y+36),radius=5,fill='#f4f6f8',outline='#334155',width=2)
            label = labels[key]; label = '\n'.join(label[i:i+12]for i in range(0,len(label),12))
            draw.multiline_text((x,y),label,font=font,fill='black',anchor='mm',align='center')
    elif asset['kind'] == 'levee_functions':
        image = Image.new('RGB',(1160,1050),'white');draw=ImageDraw.Draw(image)
        for i,panel in enumerate(asset['panels']):
            y=55+i*310
            draw.text((40,y),panel['title'],font=font,fill='black')
            draw.line([(65,y+230),(1080,y+230)],fill='#555555',width=3)
            if i==0:
                draw.polygon([(230,y+230),(430,y+85),(670,y+85),(870,y+230)],fill='#e2ddd2',outline='#333333',width=3)
                draw.line([(230,y+230),(430,y+85)],fill='#475569',width=9)
            elif i==1:
                draw.polygon([(440,y+230),(520,y+85),(630,y+85),(700,y+230)],fill='#d9e2ea',outline='#333333',width=3)
            else:
                draw.polygon([(360,y+230),(400,y+150),(480,y+150),(510,y+230)],fill='#d9e2ea',outline='#333333',width=3)
                draw.polygon([(400,y+150),(510,y+85),(680,y+85),(820,y+230),(510,y+230),(480,y+150)],fill='#e2ddd2',outline='#333333',width=3)
                draw.line([(480,y+150),(510,y+230)],fill='#475569',width=5)
            draw.text((65,y+260),panel['functions'],font=small,fill='black')
        draw.text((40,1000),asset['notice'],font=small,fill='black')
    else: raise ValueError('Unsupported diagram template')
    data=BytesIO();image.save(data,format='PNG');data.seek(0)
    return data
