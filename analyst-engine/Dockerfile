FROM python:3.11-slim

WORKDIR /app

ENV PYTHONUNBUFFERED=1
ENV PLAYWRIGHT_BROWSERS_PATH=/app/.playwright

COPY requirements.txt .

RUN pip install --no-cache-dir -r requirements.txt

# Playwright Chromium + sistem bağımlılıkları
# KAP (Kamuyu Aydınlatma Platformu) client-side rendered — headless browser zorunlu
RUN playwright install chromium --with-deps

# Duygu modelleri (torch + iki BERT) 21.12.2026'da kaldırıldı: yön artık ton.py'deki
# açık kurallardan geliyor (görülmemiş 210 başlıkta %75 doğru, modeller %37).

COPY . .

CMD ["python", "main.py"]
