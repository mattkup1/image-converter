from PIL import Image, ImageDraw
import subprocess, shutil, sys
from pathlib import Path
S=1024
def draw(size=S):
    k=4; N=size*k
    im=Image.new("RGBA",(N,N),(0,0,0,0)); d=ImageDraw.Draw(im)
    m=int(N*0.055)
    d.rounded_rectangle((m,m,N-m,N-m),radius=int(N*0.225),fill=(15,26,20,255))
    # dot (the "." in ".jpg")
    r=int(N*0.085); cx,cy=int(N*0.27),int(N*0.66)
    d.ellipse((cx-r,cy-r,cx+r,cy+r),fill=(255,74,20,255))
    # two stacked bars = source file, arrow = conversion
    w=int(N*0.075)
    y=int(N*0.50)
    d.rounded_rectangle((int(N*0.20),int(N*0.30),int(N*0.46),int(N*0.30)+w),radius=w//2,fill=(125,143,132,255))
    d.rounded_rectangle((int(N*0.20),int(N*0.43),int(N*0.38),int(N*0.43)+w),radius=w//2,fill=(125,143,132,255))
    ax0,ax1,ay=int(N*0.48),int(N*0.80),int(N*0.50)
    d.line((ax0,ay,ax1,ay),fill=(255,255,255,255),width=int(N*0.075))
    hd=int(N*0.15)
    d.line((ax1-hd,ay-hd,ax1,ay),fill=(255,255,255,255),width=int(N*0.075))
    d.line((ax1-hd,ay+hd,ax1,ay),fill=(255,255,255,255),width=int(N*0.075))
    for p in ((ax1,ay),(ax1-hd,ay-hd),(ax1-hd,ay+hd)):
        rr=int(N*0.0375); d.ellipse((p[0]-rr,p[1]-rr,p[0]+rr,p[1]+rr),fill=(255,255,255,255))
    return im.resize((size,size),Image.LANCZOS)
out=Path(sys.argv[1]); iset=out/"icon.iconset"; iset.mkdir(parents=True,exist_ok=True)
for base in (16,32,128,256,512):
    draw(base).save(iset/f"icon_{base}x{base}.png")
    draw(base*2).save(iset/f"icon_{base}x{base}@2x.png")
subprocess.run(["iconutil","-c","icns",str(iset),"-o",str(out/"AppIcon.icns")],check=True)
draw(512).save(out/"preview.png")
