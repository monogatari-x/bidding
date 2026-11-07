"""内部QA：整页缩略图用于定位，正文裁切保留原始像素，不能替代人工查看。"""
from pathlib import Path
import argparse,json
from PIL import Image,ImageDraw
from pypdf import PdfReader


def main():
    ap=argparse.ArgumentParser();ap.add_argument('folder',type=Path);args=ap.parse_args()
    root=args.folder;render=root/'render';out=root/'qa';out.mkdir(exist_ok=True)
    pdf=PdfReader(render/'chapter.pdf');pages=[];outside=[]
    for i,page in enumerate(pdf.pages,1):
        path=render/f'page-{i}.png';im=Image.open(path).convert('RGB')
        box=(185,150,1209,1900)
        im.crop(box).save(out/f'body-{i}.png')
        band=im.crop((0,150,im.width,1900)).convert('L').point(lambda p:255 if p<235 else 0)
        if band.crop((0,0,185,band.height)).getbbox()or band.crop((1209,0,band.width,band.height)).getbbox():outside.append(i)
        pages.append({'page':i,'image':str(path),'native_body_crop':str(out/f'body-{i}.png'),'crop_box':box,'native_scale':1})
    for start in range(0,len(pages),12):
        sheet=Image.new('RGB',(990,1888),'#dddddd');draw=ImageDraw.Draw(sheet)
        for j,item in enumerate(pages[start:start+12]):
            im=Image.open(item['image']).convert('RGB');im.thumbnail((320,452))
            x=(j%3)*330+5;y=(j//3)*472+18
            sheet.paste(im,(x,y));draw.text((x,y-15),str(item['page']),fill='black')
        sheet.save(out/f'layout-{start//12+1}.png')
    data={'page_count':len(pages),'pages':pages,'outside_native_body_crop':outside,
          'reviewed_pages':[],'review_mode':'whole-page overview plus each body at native pixel scale; not yet reviewed','formal_acceptance':False}
    (root/'visual-qa.json').write_text(json.dumps(data,ensure_ascii=False,indent=2),encoding='utf-8')
    print('PREPARED',len(pages),'NATIVE_CROP_OVERRIDES',outside)


if __name__=='__main__':main()
