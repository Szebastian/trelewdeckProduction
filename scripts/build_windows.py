import PyInstaller.__main__
import os
import shutil
from pathlib import Path
from PIL import Image

def build():
    project_root = Path(__file__).resolve().parents[1]
    os.chdir(project_root)
    
    print(f"Iniciando construcción en: {project_root}")
    
    # 0. Limpiar carpetas previas para evitar conflictos de caché
    for folder in ["build", "dist"]:
        path = project_root / folder
        if path.exists():
            print(f"Limpiando {folder}...")
            shutil.rmtree(path)

    # 1. Asegurar que el splash screen existe
    splash_path = project_root / "splash.png"
    if not splash_path.exists():
        print("Error: splash.png no encontrado. Ejecuta scripts/generate_splash.py primero.")
        return

    # 2. Generar icono a partir del splash (simple crop/resize)
    icon_path = project_root / "icon.ico"
    if not icon_path.exists():
        img = Image.open(splash_path)
        # Crear un icono cuadrado
        size = min(img.size)
        left = (img.width - size) // 2
        top = (img.height - size) // 2
        img_cropped = img.crop((left, top, left + size, top + size))
        img_cropped.save(icon_path, format='ICO', sizes=[(256, 256), (128, 128), (64, 64), (32, 32)])
        print("Icono 'icon.ico' generado.")

    # 3. Definir rutas de datos
    web_assets = f"{project_root}/src/dj_automix/infrastructure/ui/web;dj_automix/infrastructure/ui/web"
    
    # 3.1 Solo limpiar base de datos local si se pasa --clean-db (no borrar el set del usuario)
    import sys
    db_file = project_root / "data" / "store.sqlite"
    if "--clean-db" in sys.argv and db_file.exists():
        print(f"Limpiando base de datos local: {db_file}")
        try:
            import sqlite3
            with sqlite3.connect(str(db_file)) as conn:
                conn.execute("CREATE TABLE IF NOT EXISTS plan (id INTEGER)")
                conn.execute("CREATE TABLE IF NOT EXISTS tracks (path TEXT)")
                conn.execute("DELETE FROM plan")
                conn.execute("DELETE FROM tracks")
                conn.commit()
            print("Base de datos limpiada exitosamente.")
        except Exception as e:
            print(f"Advertencia: No se pudo limpiar la base de datos: {e}")

    # 4. Argumentos de PyInstaller (--onefile para evitar que se separe el .exe de _internal\)
    args = [
        '--name=Trelew Deck Open Source',
        '--onefile',
        '--windowed',
        '--noconfirm',
        '--clean',
        f'--icon={icon_path}',
        f'--add-data={web_assets}',
        '--collect-all=dj_automix',
        '--collect-all=webview',
        '--collect-submodules=webview',
        '--collect-all=mido',
        '--collect-all=rtmidi',
        '--copy-metadata=pywebview',
        '--hidden-import=webview.platforms.winforms',
        '--hidden-import=clr',
        '--hidden-import=mido.backends.rtmidi',
        '--paths=src',
        str(project_root / "launcher.py"),
    ]
    
    print("Ejecutando PyInstaller...")
    PyInstaller.__main__.run(args)
    print("\n¡Construcción finalizada!")
    print(f"El ejecutable se encuentra en: {project_root / 'dist' / 'Trelew Deck Open Source'}")

if __name__ == "__main__":
    build()
