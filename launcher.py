import sys
import os
import traceback
from tkinter import messagebox

# Forzar importación de dependencias críticas para que PyInstaller las vea
try:
    import webview
    import sounddevice
    import tkinterdnd2
except ImportError:
    pass

def launch():
    try:
        # Añadir 'src' al path para encontrar dj_automix si no está instalado
        src_path = os.path.join(os.path.dirname(__file__), "src")
        if os.path.exists(src_path):
            sys.path.insert(0, src_path)
            
        from dj_automix.interfaces.gui import main
        main()
    except Exception as e:
        error_msg = f"Error crítico al lanzar la aplicación:\n\n{str(e)}\n\n{traceback.format_exc()}"
        print(error_msg)
        try:
            messagebox.showerror("Error de Lanzamiento", error_msg)
        except:
            pass
        sys.exit(1)

if __name__ == "__main__":
    launch()
