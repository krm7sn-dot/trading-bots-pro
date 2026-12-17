# Gold + Qawi Trading Bots (revised)

هذا المستودع يحتوي مشروعين مستقلين: `gold_bot` للذهب و`qawi_bot` للفوركس. تم الإبقاء على منطق التحليل الأصلي قدر الإمكان مع إصلاحات تشغيلية وأمنية.

## المتطلبات
- Python 3.10 أو أحدث (يفضّل 3.11/3.12).
- اتصال إنترنت.
- مفتاح Telegram Bot لكل بوت.
- مفتاح Twelve Data صالح.
- في Qawi: يلزم Tesseract OCR إذا أردت ميزة قراءة صور أزواج العملات؛ ثبّت Tesseract وأضفه إلى PATH.

## التثبيت
```bash
python -m venv .venv
# Linux/macOS
source .venv/bin/activate
# Windows PowerShell: .venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

## إعداد Gold
```bash
cd gold_bot
cp .env.example .env
# عدّل GOLD_BOT_TOKEN و TD_API_KEY
python gold_bot.py
```

## إعداد Qawi
في نافذة طرفية أخرى:
```bash
cd qawi_bot
cp .env.example .env
# عدّل BOT_TOKEN و TD_API_KEY
python signal_bot.py
```

لا تضع مفاتيحك داخل الكود ولا تشارك ملفات `.env`. `ADMIN_ID` إلزامي ويجب أن يكون رقم مستخدمك الشخصي في Telegram؛ يمنع التشغيل إذا لم يتم ضبطه. تتم مقارنة هوية المستخدم لا رقم المجموعة، وتبقى أوامر الإدارة مغلقة افتراضياً.

## قواعد البيانات
كل بوت يستخدم قاعدة SQLite مستقلة افتراضياً داخل مجلد `data/` الخاص به. يمكن تغيير المسار عبر `SIGNAL_DB_PATH`.

## ملاحظات مهمة قبل الإنتاج
- `ai_validator.py` تحقق محلي بسيط ومتوافق مع واجهة الكود؛ لا يدّعي الاتصال بـ Gemini أو أي نموذج خارجي.
- نتائج الصفقات تعتمد على سعر Twelve Data عند انتهاء الفريم، ولا تمثل backtest احترافياً ولا تضمن تنفيذ الصفقة بسعر الدخول.
- الأخبار والتقويم يعتمدان على خدمات RSS/JSON خارجية وقد تتوقف أو تتغير.
- لم يتم إجراء اختبار اتصال فعلي مع Telegram أو Twelve Data لعدم توفر مفاتيح المستخدم.
- اختبر البوتين في مجموعات خاصة أولاً، وراقب السجلات قبل تفعيل الإرسال لمشتركين.

## الملفات
- `gold_bot/`: بوت الذهب، محرك التحليل، الأخبار، التتبع.
- `qawi_bot/`: بوت الفوركس، OCR، الأخبار، التتبع.
- `tests/`: اختبارات smoke للوظائف الحسابية والتحقق المحلي.
