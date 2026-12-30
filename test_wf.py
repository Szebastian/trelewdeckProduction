
import sys
from pathlib import Path
from dj_automix.infrastructure.audio.features import FfmpegAudioAnalyzer
from dj_automix.infrastructure.audio.waveform import build_waveform_pyramid, waveform_to_payload

def test_waveform(path_str):
    path = Path(path_str)
    if not path.exists():
        print(f"Error: File {path} does not exist")
        return

    print(f"Analyzing {path.name}...")
    try:
        analyzer = FfmpegAudioAnalyzer()
        mono = analyzer._decode_mono(path)
        print(f"Decoded mono samples: {len(mono)}")
        
        pyramid = build_waveform_pyramid(mono, analyzer._sr, columns=1024)
        payload = waveform_to_payload(pyramid)
        
        print(f"Waveform columns: {len(payload['min'])}")
        print(f"First 5 min values: {payload['min'][:5]}")
        print(f"First 5 max values: {payload['max'][:5]}")
        print("Success!")
    except Exception as e:
        print(f"Failed: {e}")

if __name__ == "__main__":
    if len(sys.argv) > 1:
        test_waveform(sys.argv[1])
    else:
        # Try a file from the data/imports directory
        imports_dir = Path("data/imports")
        files = list(imports_dir.glob("*.mp3"))
        if files:
            test_waveform(str(files[0]))
        else:
            print("No mp3 files found in data/imports")
