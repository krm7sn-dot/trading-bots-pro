# Zaqora Gold Bot

مشروع مستقل لبوت Zaqora Gold لتحليل الذهب XAU/USD وإرسال إشارات Telegram وفق بوابات الأمان والمخاطر.

## التشغيل
```powershell
py -m pip install -r requirements.txt
Copy-Item gold_bot/.env.example gold_bot/.env
py -m gold_bot.gold_bot
```

اضبط `GOLD_BOT_TOKEN` و`TD_API_KEY` و`ADMIN_ID` محلياً فقط. لا ترفع ملفات `.env` أو المفاتيح أو قواعد البيانات إلى Git.

## الاختبارات
```powershell
py -m compileall -q gold_bot tools tests
py -m pytest -q
```

الماسح والبث التلقائي وGemini Shadow معطلة افتراضياً. الاختبارات لا تشغّل Telegram polling أو التداول الحي. cTrader مخصص للتشخيص Demo/read-only فقط.
