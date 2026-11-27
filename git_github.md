# دليل إعداد وتشغيل مشروع LinkedIn Agent وأوامر Git و GitHub

مرجع عملي مرتّب خطوة بخطوة بدايةً من إنشاء البيئة الافتراضية واختبار المشروع وتشغيل البوت، وحتى إدارة التعديلات بـ Git ورفع المشروع على GitHub.

---

## 1. بيانات بوت تيليجرام (Telegram Bot)

**اسم البوت:** `My LinkedIn Agent`
**رابط البوت الفعّال:** [https://t.me/my_linkedinss_helper_bot](https://t.me/my_linkedinss_helper_bot)
**اليوزرنيم الفعّال:** `@my_linkedinss_helper_bot`
**ملاحظة:** اليوزرنيم الاحتياطي/السابق: `@my_linkedin_helper_bot`

---

## 2. إعداد البيئة الافتراضية وتثبيت المكتبات (PowerShell)

نفّذ الأوامر التالية بالترتيب داخل فولدر المشروع (`H:\Linkedin-Agent-main`):

### 1 إنشاء البيئة الافتراضية
python -m venv .linkedin


### 2 تفعيل البيئة الافتراضية
.\.linkedin\Scripts\Activate.ps1


> **ملاحظة في حال ظهور خطأ `running scripts is disabled`:** نفّذ السطر التالي مرة واحدة فقط ثم أعد أمر التفعيل بالأعلى:
> Set-ExecutionPolicy -ExecutionPolicy RemoteSigned -Scope CurrentUser

>
> *(وعلى **Git Bash** يكون التفعيل: `source .linkedin/Scripts/activate`، وعلى **Linux**: `source .linkedin/bin/activate`).*

### 3 تثبيت مكتبات المشروع
بعد التأكد من ظهور `(.linkedin)` في بداية سطر التيرمينال:
pip install -r requirements.txt
---

## 3. فحوصات واختبارات المشروع (Health Checks)

### 1 فحص قراءة إعدادات Groq من `.env` (Syntax + Imports + .env):
python -c "from linkedin_agent.config import load_settings; from linkedin_agent.bot import Bot; s = load_settings(); print('OK:', s.llm_provider, '|', s.groq_model, '| dry_run:', s.dry_run, '| chat_id:', s.telegram_chat_id)"



### 2 اختبار تعديلات الإعدادات بقيم وهمية (بدون التأثير على `.env`)
python -c "import os; os.environ.update({'TELEGRAM_BOT_TOKEN':'test','LLM_PROVIDER':'groq','GROQ_API_KEY':'gsk_test'}); from linkedin_agent.config import load_settings; s = load_settings(None); print(s.llm_provider, s.groq_model)"


### 3 فحص المشروع بالكامل (`Syntax + Imports + .env`)
python -c "from linkedin_agent.config import load_settings; from linkedin_agent.bot import Bot; s = load_settings(); print('OK:', s.llm_provider, '|', s.groq_model, '| dry_run:', s.dry_run, '| chat_id:', s.telegram_chat_id)"


### 4 عرض الموديلات المتاحة فعلياً على مفتاح Groq
python -c "import httpx; from linkedin_agent.config import load_settings; s = load_settings(); r = httpx.get('https://api.groq.com/openai/v1/models', headers={'Authorization': f'Bearer {s.groq_api_key}'}); [print(m['id']) for m in sorted(r.json().get('data', []), key=lambda x: x['id'])]"


### 5 اختبار اتصال حي بـ Groq API (Smoke Test)
python -c "import asyncio; from linkedin_agent.config import load_settings; from linkedin_agent.llm import Writer; s = load_settings(); w = Writer(s.groq_api_key, s.persona, model=s.groq_model, provider='groq'); print('Config & Groq:', asyncio.run(w._call_groq('Reply with one word.', 'Say OK')))"


### 6. اتأكد إن مفيش تعديلات مش محفوظة، وإن ملف .env وفولدر البيئة .linkedin مش داخلين ضمن ملفات Git
git status
git ls-files .env .linkedin

### 7. 
---
## 4. تشغيل وإيقاف البوت

* **تشغيل البوت:**
python -m linkedin_agent
* **إيقاف البوت:** اضغط `Ctrl + C` داخل التيرمينال.
---

## 5. تأمين الأسرار قبل التعامل مع Git (خطوة إلزامية)

قبل أي `git add` أو `git push`، تأكد أن ملف `.gitignore` يحتوي على الأسطر التالية حتى لا تُرفع مفاتيح الـ API أو فولدر البيئة على GitHub:

```gitignore

.env
.linkedin/
.venv/
__pycache__/
*.pyc

```

يمكنك فحص حالة الأمان فوراً بـ `git status` — يجب **ألا يظهر** `.env` ولا `.linkedin/` في النتائج أبداً.
---

## 6. خطوات Git من البداية حتى الحفظ المحلي (Commit)

### 1 التأكد أن المشروع معرّف على Git
git status
*(إذا كان مشروعاً جديداً تماماً ولم يتم تهيئة Git فيه بعد، نفّذ `git init` أولاً).*

### 2 إنشاء برانش جديد والانتقال إليه في خطوة واحدة
git checkout -b dev
*(أو بالصيغة الحديثة: `git switch -c dev` — ويمكنك تسميته `dev` أو `linkedin` حسب عملك).*

### 3 التأكد من البرانش الحالي
git branch
*(البرانش الذي تقف عليه يظهر باللون الأخضر وبجانبه نجمة `*`).*

### 4 إضافة الملفات للـ Staging Area
* لإضافة **كل** الملفات الجديدة والمعدّلة:
  git add .
* أو لإضافة ملف محدد فقط:
  git add environment_inst.md

### 5 حفظ التعديلات في Commit
* للـ Commit الأول أو عند وجود ملفات **جديدة**:
  git commit -m "initial setup on dev branch"

* عند تعديل ملفات **قديمة معروفة لـ Git مسبقاً** (اختصار يدمج `add` و `commit` للملفات المتعدّلة فقط، ولا يشمل الملفات الجديدة):
  git commit -am "fix: resolve syntax, indentation and update Groq default model"


### 6 التأكد من نظافة الـ Working Tree بعد الانتهاء
git status

*(النتيجة المطلوبة: `nothing to commit, working tree clean`).*

---

## 7. رفع المشروع على GitHub وعمل Push

###  أول مرة فقط (ربط المشروع بـ GitHub)

1. ادخل على [GitHub](https://github.com) واضغط **New Repository**.
2. اختر اسم الريبو (مثلاً `linkedin-agent`)، وحدّد هل هو **Private** أم **Public**.
3. **لا تضع** علامة صح على `Add a README` أو `.gitignore` (لأن الملفات موجودة بالفعل على جهازك).
4. انسخ رابط الريبو ونفّذ الأوامر التالية في التيرمينال:

* **لو المشروع جديد وليس مربوطاً بأي ريبو سابق:**
  git remote add origin https://github.com/USERNAME/REPO_NAME.git
 

* **لو المشروع كان منسوخاً (`clone`) من ريبو شخص آخر وتريد تحويله لريبو خاص بك:**
  git remote set-url origin https://github.com/USERNAME/REPO_NAME.git

* **تأكد أن الرابط تم ضبطه بشكل صحيح:**
  git remote -v

* **ارفع البرانش الحالي لأول مرة واربطه بالسيرفر (`-u`):**
  git push -u origin dev
  

  *(استبدل `dev` باسم البرانش الحالي لديك مثل `linkedin` أو `main`).*

### ب) الرفع اليومي بعد أي تعديل جديد (الروتين الثابت)
```powershell
git status
git add .
git commit -m "feat: describe your change here"
git push
```

---

## 8. مرجع سريع لأهم تعليمات Git (Git Cheat Sheet)

| الأمر | الوظيفة |
| :--- | :--- |
| `git status` | عرض حالة الملفات (جديدة، معدّلة، جاهزة للـ Commit) |
| `git log --oneline -n 10` | عرض آخر 10 Commits بشكل مختصر ومرتّب |
| `git diff` | مشاهدة التعديلات السطرية التي لم تُحفظ بعد |
| `git branch` | عرض كل البرانشات المحلية وتحديد البرانش النشط |
| `git switch main` | الانتقال إلى برانش موجود بالفعل (مثل `main` أو `linkedin`) |
| `git pull` | سحب أحدث التعديلات من GitHub إلى جهازك |
| `git merge dev` | دمج تعديلات برانش `dev` داخل البرانش الذي تقف عليه حالياً |
| `git restore file.py` | التراجع عن التعديلات غير المحفوظة في ملف معين وإرجاعه لآخر Commit |
| `git reset HEAD file.py` | إخراج ملف من الـ Staging Area (التراجع عن `git add`) بدون مسح تعديلاته |
| `git stash` | حفظ تعديلاتك المؤقتة في "دُرج جانبي" لتنظيف البرانش مؤقتاً |
| `git stash pop` | استرجاع التعديلات التي حفظتها بـ `git stash` |
| `git commit --amend -m "new msg"` | تعديل رسالة آخر Commit (قبل عمل `push` فقط) |

### صيغة احترافية مقترحة لرسائل الـ Commit (Conventional Commits)
* `feat:` لإضافة ميزة جديدة (مثل: `feat: add groq llm provider support`).
* `fix:` لإصلاح خطأ (مثل: `fix: resolve indentation error in llm.py`).
* `docs:` لتحديث ملفات الشرح والتوثيق (مثل: `docs: update environment_inst.md`).
* `refactor:` لإعادة ترتيب الكود بدون تغيير وظيفته.

---

## 9. أوامر PowerShell والتيرمينال المفيدة للمشروع

* **الرجوع خطوة للخلف في المسار:**
  cd ..

* **عرض الملفات والفولدرات ومعلوماتها:**
  dir

* **عرض المكتبات التي بُني عليها المشروع:**
  Get-Content requirements.txt

* **عرض كل سطور الـ `import` في ملفات المشروع دفعة واحدة:**
  Select-String -Path linkedin_agent\*.py -Pattern "^(import |from )"

* **معنى علامة `&&` في التيرمينال:** تعني نفّذ الأمر الأول، وإذا نجح بدون أخطاء نفّذ الأمر الثاني فوراً (مثال: `git add . && git commit -m "update"`).
* **أخذ نسخة احتياطية كاملة مضغوطة على الهارد (بدون فولدر البيئة الكبير):**
  Get-ChildItem -Force | Where-Object { $_.Name -notin '.linkedin', '__pycache__' } | Compress-Archive -DestinationPath "H:\Linkedin-Agent-backup.zip" -Force


### فتح الفولدر مباشرة في Windows Explorer من التيرمينال:
explorer .

### طباعة المسار الكامل في التيرمينال:
pwd

