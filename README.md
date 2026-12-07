# PharmaGlobe Mobile

**Your Global Travel Health Companion** — a cross-platform mobile application (Android, iOS, and Desktop) built with **Python, Kivy, KivyMD, and OpenCV** that helps international travelers identify over-the-counter (OTC) medicines abroad, scan product barcodes, translate packaging details into 9 languages, compare home-country equivalents, and consult an AI health assistant—even offline.

Inspired by Payke's traveler-friendly shopping & scanning UX and styled with a custom **Black Clover Dark Theme** (Obsidian, Grimoire Charcoal, Golden Dawn Gold, and Anti-Magic Crimson).

---

## Screenshots

| Login & Preferences | Home Dashboard | Smart Search & Filters |
| :---: | :---: | :---: |
| <img src="docs/images/01_login.png" width="230" alt="Login Screen" /> | <img src="docs/images/02_home.png" width="230" alt="Home Screen" /> | <img src="docs/images/04_search.png" width="230" alt="Search Screen" /> |

| Product Details & Translation | Scan Rankings | AI Health Consultant | My Page & Settings |
| :---: | :---: | :---: | :---: |
| <img src="docs/images/03_details.png" width="185" alt="Product Details" /> | <img src="docs/images/05_ranking.png" width="185" alt="Scan Rankings" /> | <img src="docs/images/06_chat.png" width="185" alt="AI Chat" /> | <img src="docs/images/07_mypage.png" width="185" alt="My Page" /> |

---

## Key Features

- **Live Barcode & QR Scanner (`barcode_helper.py`)**
  - Real-time GPU texture frame capture using OpenCV (`BarcodeDetector` + `QRCodeDetector`).
  - Dual-speed pipeline: lightweight **fast mode** during live auto-scanning to preserve mobile battery/FPS, and an exhaustive **multi-orientation, upscaled, sharpened, and tilt-corrected** pipeline on manual capture.
  - Multi-tier resolution waterfall: **Local OTC Barcode Map → OpenFDA Direct UPC/NDC → UPCitemdb Global Registry → Local/FDA Name Matching**.
  - Async Android `CAMERA` runtime permission flow plus manual barcode entry and one-tap Demo Scan.

- **Offline-First Global OTC Medicine Database (`med_database.py`)**
  - **60 curated OTC medicines** with bundled product imagery across **8 countries** (Japan, USA, UK, France, Germany, Spain, South Korea, India) and **6 categories** (Pain Reliever, Cold & Flu, Digestive Health, Allergy, First Aid, Supplements).
  - **Equivalent Medicine Comparator**: Select your home country on any product page to instantly see matching local OTC alternatives by therapeutic category.

- **9-Language Label Translator (`ai_helper.py`)**
  - One-tap translation of indications, benefits, dosage, and safety warnings into **English, Japanese, French, Spanish, German, Korean, Hindi, Nepali, and Chinese**.
  - Powered by **Gemini 2.5 Flash REST API** when an API key is configured, with a zero-key Google Translate fallback and automatic Romanized phonetic transliteration for scripts without bundled fonts.

- **AI Health Consultant & Dev Assistant (`ai_helper.py`)**
  - Context-aware **Gemini 2.5 Flash** integration via lightweight `requests` (zero heavy gRPC native dependencies for fast Android APK compilation).
  - Injects verified database dosing/age-limit facts directly into prompts to prevent hallucinated safety restrictions, and gracefully falls back to an offline symptom-matching engine when offline or without an API key.
  - Direct **"Ask AI Pharmacist"** handoff from any Product Details page.

- **Native-Feel Custom Touch Scrolling (`ResponsiveScrollView` & `SmoothScrollEffect`)**
  - Solves Kivy's classic `ScrollView` touch-timeout lag and child-card grab blocking.
  - Instant zero-delay taps/ripples on cards and chips, immediate drag interception from any text/card surface, axis-aware yielding for nested horizontal chip bars inside vertical screens, clean KivyMD ripple cancellation (`fade_out`), and velocity/overscroll clamping.

- **Engagement, Rewards & Persistence**
  - Payke-style loyalty points (`P`), **Lucky Clover Roulette** (enforced 3 spins/day), **Doctor's Tic-Tac-Toe**, vector-icon **Medical Memory Match**, redeemable cashier barcode vouchers, persistent **Wishlist**, **Scan & View History**, dynamic **Notifications**, and interactive **System Settings**—all persisted locally in JSON.

---

## Architecture & Project Structure

```text
pharmaglobe-mobile/
├── main.py                      # KivyMD app, Black Clover UI, ResponsiveScrollView & controllers
├── med_database.py              # Curated 60-medicine offline OTC dataset (8 countries, 6 categories)
├── barcode_helper.py            # OpenCV fast/full barcode & QR decoder + multi-source UPC lookup
├── ai_helper.py                 # Gemini 2.5 Flash REST client, offline fallback AI & 9-language translator
├── openfda_helper.py            # Live US OpenFDA drug label & NDC API integration
├── online_resolver.py           # Wikipedia & DuckDuckGo global online medicine fallback resolver
├── validate_mobile_app.py       # Automated 6-suite validation & Android/iOS parity checker
├── buildozer.spec               # Android APK build specification (API 33, lean asset exclusions)
├── requirements.txt             # Python dependencies
├── NotoSansJP-Regular.otf       # Bundled CJK + Latin font for crisp Japanese/English rendering
├── images/                      # 60 bundled OTC product images (med_0.png – med_59.png)
├── docs/images/                 # Verified rendered showcase screens
├── pharmaglobe-ios/             # Xcode / kivy-ios project with 100% synced Python core modules
└── .github/workflows/
    └── build_android.yml        # Automated CI pipeline compiling & releasing the Android APK
```

---

## Tech Stack

| Layer | Technologies |
| :--- | :--- |
| **Mobile UI Framework** | Python 3.11+, Kivy, KivyMD (Material Design) |
| **Computer Vision** | OpenCV (`cv2.barcode.BarcodeDetector`, `QRCodeDetector`), Pillow, NumPy |
| **AI & Translation** | Gemini 2.5 Flash REST API, Google Translate fallback, offline rule engine |
| **External Medical APIs** | OpenFDA Drug Label / NDC API, UPCitemdb, Wikipedia REST API, DuckDuckGo |
| **Packaging & CI/CD** | Buildozer, python-for-android, GitHub Actions (automated APK releases), kivy-ios / Xcode |

---

## Getting Started

### 1. Run Locally on Desktop (macOS / Linux / Windows)

```bash
git clone https://github.com/PZ48HCE/pharmaglobe-mobile.git
cd pharmaglobe-mobile

python3 -m venv .venv
source .venv/bin/activate  # On Windows: .venv\Scripts\activate
pip install -r requirements.txt

python main.py
```

*(Optional)* Enable live Gemini AI responses by setting an environment variable or entering your key inside **My Page → Gemini AI API Key**:
```bash
export GEMINI_API_KEY="your-api-key-here"
```

### 2. Install on Android (Pre-Built APK)

Every push to `main` triggers the GitHub Actions workflow (`.github/workflows/build_android.yml`), which compiles a fresh debug APK and publishes it automatically under **GitHub Releases**:

1. Open the [**Latest Android APK Release**](https://github.com/PZ48HCE/pharmaglobe-mobile/releases/tag/latest).
2. Download the `.apk` file to your Android device (Android 7.0 / API 24+).
3. Allow installation from your browser/files app and launch **PharmaGlobe Mobile**.

### 3. Run Automated Validation Suite

```bash
python validate_mobile_app.py
```

Validates module imports, 60-medicine database & local image asset integrity, OpenCV fast/full barcode decoding and local/loyalty lookups, AI offline fallback responses, multi-language translation & Romanization, and 100% Android/iOS source parity.

---

## Medical Disclaimer

PharmaGlobe Mobile is intended for **informational and educational purposes only**. It is not a substitute for professional medical advice, diagnosis, or treatment. Always read official product packaging and consult a qualified doctor or pharmacist before taking any medication.
