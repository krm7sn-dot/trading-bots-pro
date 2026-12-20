# نشر Zaqora على Ubuntu VPS

هذا الدليل ينشر واجهة Zaqora الموحدة (Gold + Forex) عبر Docker Compose على خادم Ubuntu LTS. النشر الافتراضي آمن: وضع الفحص الجاف لا يبدأ polling أو workers أو طلبات مزودي البيانات. تشغيل الخدمة بصورة مستمرة يتطلب موافقة تشغيلية منفصلة.

## المتطلبات

- Ubuntu Server 22.04 أو 24.04 LTS، ويفضّل 2 vCPU و4 GB RAM و30 GB SSD كبداية.
- وصول SSH بحساب sudo، وتحديثات أمنية مفعّلة.
- Docker Engine وملحق Docker Compose v2.
- توكن Telegram واحد للواجهة الموحدة، Telegram numeric admin ID، ومفتاح Twelve Data.
- تكاليف الوسيط الحقيقية لكل رمز مستخدم. لا تستخدم قيمًا تقديرية لفتح بوابة المخاطر.

لا تفتح أي منفذ inbound للتطبيق؛ Telegram يستخدم polling عبر اتصال صادر. افتح SSH فقط، وقيّد SSH إلى عنوان IP موثوق متى أمكن.

## 1. تجهيز Ubuntu

اتصل بالخادم عبر SSH، ثم نفّذ:

```bash
sudo apt-get update
sudo apt-get upgrade -y
sudo apt-get install -y ca-certificates curl git ufw
sudo ufw allow OpenSSH
sudo ufw enable
```

ثبّت Docker Engine وCompose v2 من مستودع Docker الرسمي الخاص بتوزيعة Ubuntu، ثم تحقق:

```bash
docker --version
docker compose version
```

أضف مستخدم النشر إلى مجموعة docker فقط إذا كنت تقبل أن عضوية هذه المجموعة تمنح صلاحيات root عمليًا. الخيار الأكثر تحفظًا هو تشغيل أوامر Docker عبر sudo.

## 2. تنزيل المشروع

```bash
sudo mkdir -p /opt/zaqora
sudo chown "$USER":"$USER" /opt/zaqora
git clone https://github.com/krm7sn-dot/trading-bots-pro.git /opt/zaqora/app
cd /opt/zaqora/app
git checkout main
git pull --ff-only origin main
```

تأكد أن النسخة المطلوبة هي commit موثوق من main. لا تضع ملفات قواعد البيانات أو ملفات .env أو مفاتيح API داخل Git.

## 3. إعداد الأسرار

```bash
cp .env.example .env
chmod 600 .env
nano .env
```

املأ القيم التالية محليًا على الخادم فقط:

- `ZAQORA_BOT_TOKEN`: توكن البوت الموحد.
- `ADMIN_ID`: رقم حساب Telegram الإداري.
- `TD_API_KEY`: مفتاح Twelve Data.
- `UNIFIED_DRY_RUN=1`: يبقى مفعّلًا في مرحلة التحقق الأولى.
- `GOLD_RISK_COSTS_JSON` و`QAWI_RISK_COSTS_JSON`: تكاليف فعلية ومعتمدة لكل الرموز التي ستستخدمها، حسب مخطط إعدادات المحرك.
- `GOLD_RISK_MAX_DAILY_DRAWDOWN_PCT` و`QAWI_RISK_MAX_DAILY_DRAWDOWN_PCT`: حدود المخاطر التي قررها المشغّل.

اترك Gemini shadow وGold scanner وbroadcast معطلة كما في القالب. لا تضع التوكنات في أوامر shell أو GitHub أو سجلات الطرفية. لا تستخدم ملفي `gold_bot/.env` و`qawi_bot/.env` عند تشغيل الواجهة الموحدة.

## 4. بناء الصورة والتحقق الآمن

من مجلد المشروع:

```bash
sudo docker compose build --pull
sudo docker compose config --quiet
sudo docker compose run --rm zaqora
```

في هذه المرحلة يجب أن يكون `UNIFIED_DRY_RUN=1`. ينشئ التطبيق إعداداته ويتحقق منها ثم ينتهي؛ **هذا ليس خادمًا دائمًا ولا اختبارًا لإصدار الإشارات**. لا تضف سياسة restart في مرحلة الفحص الجاف لأن العملية تنتهي عمدًا.

بعد ذلك راجع الإعدادات، تكاليف المخاطر، النسخ الاحتياطي، وفحوص البيانات الحية read-only. لا تعتبر نجاح Docker build أو CI أو diagnostics تصريحًا بتشغيل polling أو دليلًا على ربحية الإشارات.

## 5. تشغيل مستمر بعد موافقة المشغّل

ملف `docker-compose.vps.yml` يضيف سياسة إعادة التشغيل التلقائي. لا تستخدمه مع وضع الفحص الجاف.

فقط بعد موافقة صريحة على تشغيل Telegram polling، وبعد اكتمال مراجعة إعدادات المخاطر والنسخ الاحتياطي، غيّر `UNIFIED_DRY_RUN=0` في `.env` ثم نفّذ:

```bash
sudo docker compose -f docker-compose.yml -f docker-compose.vps.yml up -d --build
sudo docker compose -f docker-compose.yml -f docker-compose.vps.yml ps
sudo docker compose -f docker-compose.yml -f docker-compose.vps.yml logs --tail=100 -f zaqora
```

للإيقاف:

```bash
sudo docker compose -f docker-compose.yml -f docker-compose.vps.yml down
```

للتحديث لاحقًا، أوقف الخدمة، خذ نسخة احتياطية، اسحب commit محددًا من main، ثم أعد البناء. لا تشغّل أكثر من نسخة من هذا التطبيق؛ منسق مزودي البيانات وحدّ المعدل محلي للعملية الواحدة وليس موزعًا بين الخوادم.

## 6. التخزين والنسخ الاحتياطي

يستخدم Compose وحدتي تخزين منفصلتين باسمَي `gold-data` و`forex-data`. تحتويان قواعد SQLite وملفات runtime. لا تحذف الوحدات عند التحديث، ولا تستخدم `docker compose down -v` في التشغيل المعتاد.

خذ نسخة احتياطية دورية من محتويات الوحدتين وقواعد البيانات، وخزّنها خارج الخادم أو في مخزن مشفر منفصل. اختبر الاستعادة فعليًا على نسخة منفصلة. راجع `docs/OPERATIONS.md` لإجراءات SQLite وOutbox والاستعادة.

## 7. مراقبة التشغيل

- استخدم `docker compose ps` و`docker compose logs` لمراجعة حالة الحاوية.
- استخدم أمر Telegram الإداري `/health` لمراجعة سلامة SQLite وOutbox وإعداد المخاطر.
- راقب مساحة القرص، الذاكرة، إعادة تشغيل الحاوية، ومعدل استهلاك Twelve Data.
- عند calendar unavailable أو rate-limited أو بيانات قديمة/ناقصة، يجب أن تبقى الإشارات محجوبة وفق fail-closed.
- التسليم عبر Telegram at-least-once؛ قد تتكرر رسالة في ظروف crash/recovery.

## حدود هذا الدليل

هذا نشر لبوت Telegram لإشارات وتحليلات السوق، وليس اتصالًا بمنصة وسيط لتنفيذ الصفقات. لا يشغّل هذا الدليل تداولًا آليًا لدى وسيط، ولا يضمن توفر VPS أو Telegram أو مزودي البيانات دون انقطاع، ولا يثبت الأداء أو الربحية. لا تفعّل بث المشتركين أو الماسح التلقائي إلا بعد مراجعة منفصلة وموافقة صريحة.
