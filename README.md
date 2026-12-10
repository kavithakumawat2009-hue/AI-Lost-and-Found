# The Lost & Found Detective

An AI-powered Lost & Found web platform that matches lost and found items using visual image similarity, NLP description matching, location overlap, and timestamp alignment, with secret ownership verification before unlocking contact details.

## Features
- **User Authentication:** Secure registration and login with hashed passwords (`werkzeug.security`) and HTTP-only session cookies.
- **Lost & Found Reporting:** Report items with categories, descriptions, locations, timestamps, and image uploads.
- **AI-Based Matching (`ai_matcher.py`):** Combines Pillow `ImageStat` RGB color signatures, cosine text similarity, location matching, and timeline scoring.
- **Ownership Verification:** Finders set a secret verification question; contact details stay private until the owner answers correctly.
- **Notifications & Recovery Tracking:** Real-time dashboard alerts and end-to-end recovery status updates.

## Tech Stack
- **Frontend:** HTML, CSS, JavaScript
- **Backend:** Python Flask, Gunicorn
- **Database:** SQLite with indexed queries
- **Deployment:** GitHub & Render

## Running Tests
```bash
python -m unittest test_app.py -v