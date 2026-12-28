# Mandu Check API + demo website. Default backend is "cached" (sample pages only, no GPU).
# For real reading, point MANDU_BACKEND=openai at an OpenAI-compatible server (for example Patram on vLLM).
FROM python:3.11-slim
WORKDIR /app
COPY requirements-api.txt .
RUN pip install --no-cache-dir -r requirements-api.txt
COPY . .
ENV MANDU_BACKEND=cached
EXPOSE 8000
CMD ["uvicorn", "api.app:app", "--host", "0.0.0.0", "--port", "8000"]
