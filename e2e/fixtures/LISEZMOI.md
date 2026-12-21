Sons de test générés par ffmpeg (sons purs, aucune voix ni enregistrement réel) :

    ffmpeg -f lavfi -i "sine=frequency=440:duration=0.3:sample_rate=16000" -ac 1 -c:a pcm_s16le court-0.3s.wav
    ffmpeg -f lavfi -i "sine=frequency=330:duration=5:sample_rate=16000" -af volume=0.5 -ac 1 -c:a pcm_s16le micro-parole.wav
    ffmpeg -f lavfi -i "sine=frequency=550:duration=9.2:sample_rate=48000" -ac 1 -c:a libopus -b:a 24k parole.webm
    ffmpeg -f lavfi -i "anullsrc=r=16000:cl=mono:d=1" -f lavfi -i "anoisesrc=d=1.5:c=pink:r=16000:a=0.5" -f lavfi -i "anullsrc=r=16000:cl=mono:d=3" -filter_complex "[1]volume='0.35+0.65*abs(sin(2*PI*2.5*t))':eval=frame[a];[0][a][2]concat=n=3:v=0:a=1" -ac 1 -c:a pcm_s16le phrase-puis-silence.wav   # 1 s de silence, 1,5 s de bruit rose modulé comme des syllabes, 3 s de silence
    ffmpeg -f lavfi -i "anullsrc=r=16000:cl=mono:d=3" -ac 1 -c:a pcm_s16le silence.wav
