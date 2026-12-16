Sons de test générés par ffmpeg (sons purs, aucune voix ni enregistrement réel) :

    ffmpeg -f lavfi -i "sine=frequency=440:duration=0.3:sample_rate=16000" -ac 1 -c:a pcm_s16le court-0.3s.wav
    ffmpeg -f lavfi -i "sine=frequency=330:duration=5:sample_rate=16000" -af volume=0.5 -ac 1 -c:a pcm_s16le micro-parole.wav
    ffmpeg -f lavfi -i "sine=frequency=550:duration=9.2:sample_rate=48000" -ac 1 -c:a libopus -b:a 24k parole.webm
