FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /code

COPY app/requirements.txt /code/app/requirements.txt
RUN pip install --upgrade pip && pip install -r /code/app/requirements.txt

COPY app /code/app
COPY tests /code/tests
COPY scripts /code/scripts
COPY pyproject.toml /code/pyproject.toml

EXPOSE 8000

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]