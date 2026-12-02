from pathlib import Path
try:
    from PIL import Image, ImageDraw, ImageFont
except ImportError:
    raise SystemExit('Pillow is not installed. Install it with pip install Pillow')

path = Path('static/images/logo.jpg')
path.parent.mkdir(parents=True, exist_ok=True)
img = Image.new('RGB', (120, 120), (255, 255, 255))
d = ImageDraw.Draw(img)
try:
    font = ImageFont.truetype('arial.ttf', 24)
except Exception:
    font = ImageFont.load_default()

d.ellipse((10, 10, 110, 110), fill=(248, 151, 29), outline=(0, 0, 0), width=3)
d.text((32, 40), 'paw', fill='white', font=font)
img.save(path, 'JPEG')
print('Created placeholder logo:', path)
