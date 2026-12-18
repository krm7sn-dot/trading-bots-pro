# Changelog

## 1.1.0
- Separated Gold and Qawi SQLite databases and scoped duplicate suppression by bot.
- Added WAL mode, busy timeout, database indexes, and robust pending-signal recovery.
- Removed process-wide IPv4 DNS monkey-patches.
- Made Telegram admin checks fail-closed and compare Telegram user IDs.
- Added required startup validation for each bot's token, Twelve Data key, and admin ID.
- Ensured signal reports are sent as text even when sticker/photo delivery succeeds.
- Replaced the hard-coded Termux news patcher with a safe deprecated stub.
- Replaced invalid RSS homepage URLs with RSS endpoints and hardened FX calendar cache handling.
- Moved persistent files and caches into each project's own directory.
- Added environment templates, installation instructions, and smoke tests.

## Known limitations
- Live Telegram/Twelve Data connectivity has not been exercised in this build environment.
- AI validator is deterministic input validation, not a Gemini integration.
- OCR requires a separate Tesseract installation on the host machine.


## 2026-12-18 — تدقيق الإنتاج وإصلاحات الاعتمادية
- إضافة قوالب `.env.example` المفقودة مع أسماء توكن مستقلة للذهب والقوي.
- توحيد مصدر مسار قاعدة البيانات في أوامر الإحصائيات مع متتبع كل بوت.
- إضافة تحرير آمن لحجز تقييم الصفقة عند أخطاء العامل، مع ثلاث محاولات استرداد بتأخير تصاعدي.
- جعل حفظ ملفات الملصقات وإغلاقات OTC في Qawi وملصقات Gold ذرياً لتقليل خطر تلف JSON عند انقطاع الكتابة.
- التحقق من بنية بيانات تقويم الفوركس وملف cache وتجاهل السجلات التالفة بدلاً من إسقاط التقويم كله.
- إضافة اختبارات انحدار للحجز، وإعادة المحاولة، وقوالب البيئة، والتحقق من التقويم.
- منع إصدار إشارة من Twelve Data بعد إدخال إغلاقات OTC يدوية؛ البيانات close-only لا تكفي لمحرك OHLC، ويعرض البوت توضيحاً بدلاً من نتيجة مضللة.
