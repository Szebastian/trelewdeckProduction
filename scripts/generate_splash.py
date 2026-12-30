from PIL import Image, ImageDraw, ImageFont
import os

def create_splash():
    # Dimensiones 16:9
    width, height = 800, 450
    # Fondo oscuro profesional
    background_color = (17, 19, 23)  # #111317 (mismo que la UI)
    image = Image.new("RGB", (width, height), background_color)
    draw = ImageDraw.Draw(image)

    # Texto principal
    title = "Trelew Deck"
    subtitle = "Open Source"
    
    # Intentar usar una fuente del sistema profesional
    fonts_to_try = ["Segoe UI", "Arial", "Verdana"]
    font_title = None
    font_subtitle = None
    
    for font_name in fonts_to_try:
        try:
            # En Windows las fuentes suelen estar en C:\Windows\Fonts
            font_path = os.path.join(os.environ.get("WINDIR", "C:\\Windows"), "Fonts", font_name + "b.ttf") # Bold
            if not os.path.exists(font_path):
                 font_path = os.path.join(os.environ.get("WINDIR", "C:\\Windows"), "Fonts", font_name + ".ttf")
            
            font_title = ImageFont.truetype(font_path, 80)
            font_subtitle = ImageFont.truetype(font_path, 30)
            break
        except Exception:
            continue
            
    if font_title is None:
        font_title = ImageFont.load_default()
        font_subtitle = ImageFont.load_default()

    # Calcular posiciones
    # Usar textbbox en versiones modernas de Pillow
    try:
        bbox_title = draw.textbbox((0, 0), title, font=font_title)
        w_t, h_t = bbox_title[2] - bbox_title[0], bbox_title[3] - bbox_title[1]
        
        bbox_subtitle = draw.textbbox((0, 0), subtitle, font=font_subtitle)
        w_s, h_s = bbox_subtitle[2] - bbox_subtitle[0], bbox_subtitle[3] - bbox_subtitle[1]
    except AttributeError:
        # Fallback para versiones antiguas
        w_t, h_t = draw.textsize(title, font=font_title)
        w_s, h_s = draw.textsize(subtitle, font=font_subtitle)

    x_t = (width - w_t) // 2
    y_t = (height - h_t) // 2 - 30
    
    x_s = (width - w_s) // 2
    y_s = y_t + h_t + 20

    # Dibujar degradado simple o detalles
    draw.rectangle([0, height-5, width, height], fill=(52, 152, 219)) # Barra azul de progreso estética

    # Dibujar textos
    draw.text((x_t, y_t), title, fill=(255, 255, 255), font=font_title)
    draw.text((x_s, y_s), subtitle, fill=(180, 180, 180), font=font_subtitle)

    # Guardar
    image.save("splash.png")
    print("Splash screen 'splash.png' creado exitosamente.")

if __name__ == "__main__":
    create_splash()
