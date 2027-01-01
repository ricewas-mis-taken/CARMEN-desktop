import os, ctypes
ctypes.windll.user32.SetProcessDPIAware()
import screens
from PIL import Image
f, n = screens.take()
print("--- took", n, [Image.open(os.path.join(f, x)).size for x in n], [os.path.getsize(os.path.join(f, x)) for x in n], screens._rectangles())
