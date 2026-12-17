FROM pytorch/pytorch:2.6.0-cuda12.4-cudnn9-runtime

WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends \
    git libsndfile1 \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .

RUN python -m pip install --no-cache-dir \
    --index-url https://download.pytorch.org/whl/cu124 \
    torchaudio==2.6.0 \
    && python -m pip install --no-cache-dir -r requirements.txt \
    && python -m pip check

RUN git clone --depth 1 \
    https://github.com/SparkAudio/Spark-TTS.git /opt/Spark-TTS \
    && git -C /opt/Spark-TTS rev-parse HEAD

ENV PYTHONPATH=/opt/Spark-TTS

COPY app.py backend.py ./