FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /code

COPY simulator/requirements.txt /code/simulator/requirements.txt
RUN pip install --upgrade pip && pip install -r /code/simulator/requirements.txt

COPY simulator /code/simulator

CMD ["python", "-m", "simulator.main"]