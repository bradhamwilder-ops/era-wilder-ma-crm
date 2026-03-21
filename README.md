# ERA Wilder Realty — M&A Campaign CRM

A private, multi-user web CRM for tracking ERA Wilder's merger & acquisition
outreach campaign across South Carolina and Georgia.

---

## Features
- Secure login with user accounts (admin & standard user roles)
- M&A prospect database with full contact info (phone, email, LinkedIn, Facebook)
- 12-month campaign stage tracker per prospect
- Activity log (Email, Phone Call, LinkedIn DM, Facebook DM, Meeting, Note)
- Outcome tracking (Sent, Responded Positively, Meeting Booked, etc.)
- Dashboard with pipeline visualization and recent activity feed
- Admin panel to manage team members

---

## Deploy to Render (Free — ~5 minutes)

### Step 1: Create a free GitHub account
Go to https://github.com and create a free account if you don't have one.

### Step 2: Create a new GitHub repository
1. Click the "+" icon → New repository
2. Name it: `era-wilder-ma-crm`
3. Set it to **Private**
4. Click "Create repository"

### Step 3: Upload these files to GitHub
1. Click "uploading an existing file"
2. Drag all files from this folder into the upload box
   (including the `templates/` and `static/` folders)
3. Click "Commit changes"

### Step 4: Deploy on Render
1. Go to https://render.com and sign up for a free account
2. Click "New +" → "Web Service"
3. Connect your GitHub account
4. Select your `era-wilder-ma-crm` repository
5. Render will auto-detect the settings from `render.yaml`
6. Click "Deploy"

### Step 5: Add a free PostgreSQL database
1. In Render, go to "New +" → "PostgreSQL"
2. Name it: `era-crm-db`
3. Choose the **Free** plan
4. Copy the **Internal Database URL**
5. Go back to your Web Service → Environment → Add variable:
   - Key: `DATABASE_URL`
   - Value: (paste the database URL)

### Step 6: Create your admin account
1. Visit your app URL (e.g. `https://era-wilder-ma-crm.onrender.com`)
2. You'll be redirected to the setup page
3. Create your admin account with your name, email, and password
4. The 13 M&A prospects will be pre-loaded automatically

### Step 7: Invite your team
1. Log in as admin
2. Go to Admin → Add User
3. Create accounts for your team members

---

## Running Locally (Optional)

```bash
# Install dependencies
pip install -r requirements.txt

# Run the app
python app.py

# Visit: http://localhost:5000
```

---

## Important Notes

- **First user to register becomes the admin** automatically
- The 13 M&A prospects from your research are pre-loaded on first launch
- Your Render free tier app will "sleep" after 15 minutes of inactivity
  (upgrades to paid tier available for always-on hosting ~$7/mo)
- All data is stored in your PostgreSQL database on Render's servers

---

## Support

Questions? Contact Bradham Wilder: bradham.wilder@gmail.com
