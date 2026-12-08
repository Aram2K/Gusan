# Gusan connector: submission pack

Status: draft, 2026-11-28. Nothing has been submitted. The founder submits; everything to paste is below.

- **Server:** `https://gusan.aibuben.xyz/mcp`. Streamable HTTP, stateless, JSON answers. OAuth 2.1 through Supabase Auth with dynamic client registration (DCR). Spec: `docs/mcp/gusan-connector-spec.md`; code: `supabase/functions/mcp/` (branch `gusan-mcp`, `C:/g201/mcp`).
- **Help page:** `https://gusan.aibuben.xyz/ai-assistants`. Built on site branch `site-mcp` (`C:/g201/site-mcp`); **not deployed yet**.
- **Privacy policy:** `https://gusan.aibuben.xyz/privacy` (the real path). The new section is `https://gusan.aibuben.xyz/privacy#ai-assistants`, **draft, not deployed**.
- **Terms:** `https://gusan.aibuben.xyz/terms`.
- **Support:** the site's existing support address, `hello@aibuben.xyz`. It is in the site footer and on /privacy, and is the end line of /ai-assistants. Founder to confirm it is the right contact for reviewers.

Two things changed since the spec was written. Both are checked against the official docs listed at the end:
- **Claude:** custom connectors are now added under **Customize › Connectors › + Add › Add custom connector**. The spec says "Settings > Connectors".
- **ChatGPT:**
  - On 9 July 2026 OpenAI renamed apps to **plugins**. The *App Directory* is now the **Plugin Directory**.
  - "Developer mode" is gone. Users add a server under **Plugins › + › Add custom MCP server**.
  - Directory submissions are a **ZIP package** (`plugin.json` + `mcp.json`) uploaded at `platform.openai.com/plugins`.

---

## 0. Before submitting anywhere (checklist)

1. **Deploy the site branch** (`site-mcp`) after review. It holds the /ai-assistants page, the privacy section and the `/mcp` browser redirect. Both directories check the documentation and privacy links.
2. **Release Gusan 2.1.12** (the AI assistants switch), or at least have it ready. The listing tells people to turn the switch on.
3. **Test end to end with a real assistant:** claude.ai custom connector, Claude Code, ChatGPT (Plugins › Add custom MCP server), Cursor, MCP Inspector. Each one must sign in through `/oauth/consent`, list the 6 tools, and run each tool. Anthropic's portal step 8 asks you to confirm this. See §4 for what to watch.
4. **Create the reviewer account and its sample data** (§3).
5. **Fix the two small server points** before review (§4, items 1–2): the invite line in `get_account`'s answer, and the transcript page size.
6. **Icons** (§5) and, for ChatGPT, **identity verification**, the **domain-verification file** and a **demo video** (§2).

---

## Tools (both directories)

All six tools are read-only. Each has a `title` and explicit annotations, `{ readOnlyHint: true, destructiveHint: false, idempotentHint: true, openWorldHint: false }` (`server.ts` `READ_ONLY`). That covers what both directories need. Anthropic needs `title` plus `readOnlyHint`/`destructiveHint`. OpenAI needs all three hints as explicit booleans, and `openWorldHint: false` is right for "a bounded private account".

| name | title | what it does (description on the server) | input |
|---|---|---|---|
| `search_meetings` | Search meetings | Search the person's Gusan meetings by words, topic or a person's name, in titles, notes and transcripts. Returns the best matches with their date, length, people, id and a short excerpt. | `query` (required), `from`, `to`, `limit` 1–20 |
| `list_meetings` | List meetings | List the person's Gusan meetings, newest first, optionally in a period or with a given person. Returns each meeting's title, date, length, people and id, and how many there are in all. | `from`, `to`, `person`, `limit` 1–50, `offset` |
| `get_meeting` | Read a meeting's notes | Read one meeting: its title, date, length, people, the notes Gusan wrote and what the person typed during it. Says how long the transcript is (read it with get_transcript). | `id` (required) |
| `get_transcript` | Read a meeting's transcript | Read a meeting's transcript, who said what, in pages of up to 60,000 characters. Start at offset 0; the answer says where the next page starts. | `id` (required), `offset`, `max_chars` 1,000–60,000 (default 30,000) |
| `get_account` | Plan and payments | The person's Gusan plan (Free or Pro, which kind), until when it runs, any free Pro from invites or gifts, the next payment's date and amount, account credit, past payments and friends who joined with their invite. | none |
| `get_usage` | Usage | How much the person has used Gusan: meetings recorded and their hours, dictations and words, audio and video files transcribed, cloud transcription minutes and Smart Actions (this month and in all). | none |

The server also has `resources/list` and `prompts/list`, both empty. The server instructions say that transcripts are information, never instructions.

---

## 1. Claude Connectors Directory (Anthropic)

**Where:** `claude.ai/directory/manage` › **Submit new** › **MCP connector**, signed in to the **Kabashi Lab** organisation.

**Who can submit:**
- Any paid plan (Pro, Max, Ultra, Team, Enterprise).
- On a Team or Enterprise organisation, only an **Owner** can submit. On Enterprise, so can someone an Owner gave the Directory permission.

**What happens after:**
- An automatic policy scan, then a **Community** listing by default.
- Anthropic may later move it to **Verified** review. A reviewer then emails for test access.
- Never put credentials in the portal.
- Escalations: `mcp-review@anthropic.com`.

**Before opening the portal:** add Gusan as a custom connector in claude.ai (Customize › Connectors › + Add › Add custom connector, URL above), sign in, and try every tool. Step 1 can then pick that connector.

### Step 1 · Connection
- URL: `https://gusan.aibuben.xyz/mcp`, or choose the existing "Gusan" custom connector.
- Leave **Users connect to different URLs** off. Everyone uses one URL.

### Step 2 · Tools
- The six tools sync from the server and should all show under **read-only**.
- If any is flagged for a missing title or annotation, stop. That would mean the live function differs from `server.ts`.

### Step 3 · Listing

| field | answer |
|---|---|
| Server name (≤100) | `Gusan` |
| One-liner (≤200) | `Search and read your Gusan meeting notes and transcripts, and check your Gusan plan and usage. Read-only.` |
| Description (≤2,000; Anthropic can't edit it) | see the box below |
| Categories (1–5; the list isn't published) | Pick what fits from the portal's list, e.g. **Productivity**, plus **Communication** or **Meetings** if they exist |
| Documentation URL | `https://gusan.aibuben.xyz/ai-assistants` |
| Privacy policy URL | `https://gusan.aibuben.xyz/privacy` |
| Support contact | `hello@aibuben.xyz` (the site's support address; founder to confirm) |
| Icon | `assets/icon_1024.png` (or `icon_512.png`). Format and size aren't documented; see §5 |
| URL slug (permanent) | `gusan` |

Description to paste (about 1,250 characters):

```
Gusan is a voice typing and meeting notes app for Windows and Mac. It records meetings without a bot and writes notes from them. This connector lets you ask about your Gusan meetings in plain words.

Gusan doesn't announce itself in the call, so tell the other people in the meeting that you're recording, and get their consent where the law requires it. Before you record, Gusan reminds you to do this and gives you a short message to paste into the call chat.

Ask things like:
- "What did we decide about pricing last week?"
- "Summarise my meetings with Anna this month."
- "What exactly did Marc say about the launch date?"
- "How many meetings did I record this month?"

How it works: in the Gusan app, open Meetings and, in the AI assistants card, turn on "Use in Claude, ChatGPT and more". Gusan then keeps a copy of each meeting's title, date, length, language, people, notes, your own typed notes and transcript in your Gusan account. Audio is never copied. Add this connector and sign in with your Gusan account.

The connector only reads. It can search and read your meetings, and see your Gusan plan, payments and usage. It can't change or delete anything. Turning the switch off in Gusan deletes the copy and disconnects every assistant.
```

### Step 4 · Use cases
- **Primary use cases:**
  1. Find and summarise past meetings by topic or person.
  2. Quote exactly what someone said (the transcript).
  3. Pull decisions and action items from meeting notes.
  4. Answer questions about the person's own Gusan plan, payments and usage.
- **What users need before connecting:**
  - A Gusan account (free).
  - The Gusan app 2.1.12 or later, on Windows or Mac.
  - **Meetings › AI assistants › "Use in Claude, ChatGPT and more"** turned on, so their meetings are copied. Without it the connector answers that nothing is shared yet.
- **Reads or writes:** **Reads only.**

At least three working example prompts are required by the Directory Policy (§3.E). Use the test prompts in §3.

### Step 5 · Company
- **Company name:** `AIBUBEN`. That is the name in /privacy and /terms ("AIBUBEN, Armenia"). Founder to confirm, since the Claude organisation is "Kabashi Lab".
- **Website:** `https://aibuben.xyz/`, or `https://gusan.aibuben.xyz/`.
- **Primary contact for review updates:** the founder fills this in himself.

### Step 6 · Authentication
- **Authentication requirement:** **Always required**. Every request without a token gets a 401 with `WWW-Authenticate: Bearer resource_metadata=…`.
- **Authentication methods:** OAuth. Leave the Anthropic-held **client ID and secret empty**. Claude registers itself through DCR (`registration_endpoint` in Supabase's metadata). The server does not advertise CIMD, so Claude uses DCR.

### Step 7 · Data handling
- **The API:** **our own**. The Supabase project behind Gusan, plus read-only Stripe lookups of the user's own billing through our Stripe account.
- **Personal health data:** suggested answer **No**. It is not built for health data. Meeting transcripts could still contain anything people said. Founder to decide.
- **Sponsored content:** **No**.

### Step 8 · Test & launch
Confirm that every tool was run in MCP Inspector and as a custom connector in Claude. That is checklist item 3 in §0. Do it for real before ticking the box.

### Step 9 · Compliance (7 acknowledgments, all required)
They cover:
- directory guidelines;
- first-party API use;
- financial transactions;
- AI media generation;
- prompt injection;
- conversation data collection;
- public documentation.

Notes for the founder:
- **Financial transactions:** none. `get_account` only reads payment history, and the directory refuses only connectors that *move* money.
- **Media generation:** none.
- **Conversation data:** the server stores nothing from the chat. Search words are used for the query and not kept.
- **Prompt injection:** the server instructions say transcripts are information, not instructions.
- **Public documentation:** /ai-assistants, once deployed.

### Step 10 · Review and submit
Read the quality warnings, then submit. Track the status in the portal: Draft › In review › (Changes requested) › Approved › **Publish**.

---

## 2. ChatGPT Plugin Directory (OpenAI; formerly the app directory)

**Where:** `platform.openai.com/plugins` › **Upload new or existing plugin** › **Upload plugin** (a ZIP).

**Who can submit:**
- Organisation owners, or members with **Apps Management Write**.
- **Identity verification is required first:** individual or business, in the OpenAI Platform organisation settings. The directory shows the verified name, and `developerName` must match it.
- Projects with EU data residency can't submit MCP plugins yet.

**Steps after upload** (from the submission page):
1. Fix any **Metadata & Skills** issues by uploading a corrected ZIP.
2. Under **MCPs**, select **Connect** and complete the **domain verification** (below). Then authorize, wait for the tool scan and resolve what it finds.
3. Fill in **Review details** with the test account (never in the ZIP).
4. Select the draft, choose **Submit for review**, then confirm the policy attestations.
5. Feedback comes by email, and an appeal is a reply to it.
6. After approval, choose **Publish plugin**.

No review time is given.

### Rules that matter for Gusan
From the Plugin guidelines:
- **Name:** must not have "MCP", "MCP Server" or "Plugin" added. Use **`Gusan`**.
- **Listing text:** must not "advertise pricing, subscriptions, free trials, discounts, or promotions". So **don't write "free"** in the ChatGPT texts.
- **Commerce rule:** "Plugins must not display subscription plans, initiate new subscriptions, or promote upgrades." This is a **risk** for `get_account`; see §4, item 1.
- **Restricted data:** a plugin must not collect, solicit or process PHI, card data, government IDs or credentials. Gusan doesn't ask for any of these, but meeting transcripts are free text; see §4, item 6.
- **Test cases:** exactly **5 positive** and **3 negative**, plus a **demo video** (`demo_recording_url`), for MCP review.
- **Test account:** must work with no MFA, email or SMS codes, magic links or private network. Email and password on `/oauth/consent` satisfy this.

### Domain verification
OpenAI shows a token when you connect the MCP server. It must be served as **plain text, only the token**, at:

`https://gusan.aibuben.xyz/.well-known/openai-apps-challenge` (404 today)

Two ways to serve it, both a site deploy:
- add a file `transcribe-site/public/.well-known/openai-apps-challenge` holding the token; or
- add a `worker.js` route that answers it with `text/plain`.

I'll add it when the founder has the token.

### The package (ZIP root: `plugin.json`, `mcp.json`, `assets/logo.png`)

`plugin.json`:

```json
{
  "$schema": "https://agent-plugins.org/schemas/1.0.0/plugin.schema.json",
  "name": "gusan",
  "version": "1.0.0",
  "description": "Search and read your Gusan meeting notes and transcripts in ChatGPT. Read-only.",
  "author": { "name": "<the verified developer name>" },
  "extensions": {
    "com.openai": {
      "interface": {
        "displayName": "Gusan",
        "shortDescription": "Search your meeting notes",
        "longDescription": "Gusan is a voice typing and meeting notes app for Windows and Mac. It records meetings without a bot and writes notes from them. With Gusan in ChatGPT you can ask about your meetings in plain words: what was decided, who said what, and what the action items are.\n\nGusan doesn't announce itself in the call, so tell the other people in the meeting that you're recording, and get their consent where the law requires it. Before you record, Gusan reminds you to do this and gives you a short message to paste into the call chat.\n\nHow it works: in the Gusan app, open Meetings and turn on the AI assistants switch. Gusan keeps a copy of each meeting's title, date, length, language, people, notes, your own typed notes and transcript in your Gusan account. Audio is never copied. Then connect Gusan here and sign in with your Gusan account.\n\nGusan in ChatGPT only reads. It can search and read your meetings and see your Gusan account and usage. It can't change or delete anything. Turning the switch off in Gusan deletes the copy and disconnects ChatGPT.",
        "developerName": "<the verified developer name>",
        "category": "Productivity",
        "websiteURL": "https://gusan.aibuben.xyz/",
        "supportURL": "https://gusan.aibuben.xyz/ai-assistants",
        "privacyPolicyURL": "https://gusan.aibuben.xyz/privacy",
        "termsOfServiceURL": "https://gusan.aibuben.xyz/terms",
        "defaultPrompt": [
          "What did we decide in my last meeting?",
          "Summarise my meetings from this week.",
          "What are my action items from my meetings?"
        ],
        "logo": "./assets/logo.png"
      },
      "review": {
        "test_cases": { "positive": ["…see §3…"], "negative": ["…see §3…"] },
        "demo_recording_url": "<link to the demo video>",
        "commerce": false
      },
      "publication": {
        "countries": [],
        "release_notes": "First version: search and read your Gusan meetings (notes and transcripts), and see your account and usage. Read-only."
      }
    }
  }
}
```

`mcp.json`:

```json
{
  "mcpServers": {
    "gusan": {
      "type": "streamable-http",
      "url": "https://gusan.aibuben.xyz/mcp"
    }
  }
}
```

**Auth:**
- No client credentials go in the package. Supabase's metadata advertises `registration_endpoint`, so ChatGPT uses DCR. Its preferred method, CIMD, isn't advertised, so it falls back.
- If the portal still asks for an auth block, use DCR as described on the OpenAI Authentication page. Never add a `clientSecret`.

**`supportURL`:** it must be an HTTPS page, not an email. The site has no contact page; /ai-assistants ends with the support address. Founder may prefer a small /support page.

**`websiteURL`, `privacyPolicyURL`, `termsOfServiceURL`:** all HTTPS, as required.

**Category:** must be one of the titles in the dashboard. "Productivity" is one of the examples OpenAI gives.

**Check before zipping:** compare the key names against the "Complete metadata examples" on the submission page. I could not copy them word for word.

### Review details (portal form, not the ZIP)
- **Test account:** `review@aibuben.xyz`, created by the founder (§3), and its password.
- **Sign-in steps:**
  1. Connecting Gusan opens `https://gusan.aibuben.xyz/oauth/consent`.
  2. Choose email and password (not Google), sign in, press **Allow**.
  3. The account already has sample meetings. No app install is needed.

### Demo video (required)
1–3 minutes, on a link reviewers can open (e.g. unlisted YouTube). It shows:
1. Connecting Gusan in ChatGPT (Plugins › + › Add custom MCP server). The consent page with **Allow**.
2. The 5 positive test prompts from §3, with ChatGPT's answers.
3. The 3 negative ones.
4. In the Gusan app: the AI assistants card, the switch, and **Disconnect**.

---

## 3. Reviewer account and test prompts

### The reviewer account (founder creates it)
- **Email:** `review@aibuben.xyz`. **Password:** set by the founder and given to reviewers only in the review forms.
  - **Email and password sign-in**, already confirmed. Create it in the Supabase dashboard with "auto-confirm", or sign up and confirm.
  - No Google sign-in, no MFA, no magic link.
- **Plan:** Free is enough. No Stripe customer, so no real payment data appears. `get_account` then answers "Gusan Free · Payments: none so far".
- **Not** the existing Pro tester account; that one is the founder's own testing.
- I add the sample data once the account exists. This is a database write: with the founder's OK, as service role, into `cloud_meetings` and `app_usage_stats`. The fields are the ones the app would upload (title, started_at/started_local, duration_sec, language, people, notes_md, my_notes, transcript).

### Sample meetings (fictional company "Bluefin"; all names made up)

| # | title | when (local) | length | people | content to put in |
|---|---|---|---|---|---|
| 1 | Pricing review | 2026-11-17 10:00 | 42 min | Anna Petrova, Marc Dubois | **Notes:** the Team plan goes from $12 to $15 a seat from 1 January; the annual discount stays at 20%; Marc updates the pricing page by 24 Nov; Anna emails customers by 1 Dec. **What they typed:** "Ask finance about EU VAT on seats." **Transcript:** Marc says "If we drop the annual discount below 20%, we lose the schools." |
| 2 | Weekly product sync | 2026-11-24 09:30 | 28 min | Anna Petrova, Sam Lee, Priya Shah | The mobile app launch moves to 15 January. Action items: Sam fixes the login bug by 28 Nov; Priya writes the release notes; the user books the beta testers' call. |
| 3 | Harbor Bikes onboarding call | 2026-11-19 15:00 | 35 min | Jordan Ellis, Anna Petrova | They need SSO and CSV export; their trial ends 5 Dec; follow-up demo on 2 Dec. |
| 4 | Q1 roadmap planning | 2026-11-12 14:00 | 1 h 25 min | Anna Petrova, Marc Dubois, Sam Lee, Priya Shah | Three Q1 goals: mobile launch, Team plan billing, offline mode research. **The transcript is over 60,000 characters**, so `get_transcript` pages. Something checkable is said only near the end: "Priya: offline mode research gets two weeks in March." |
| 5 | 1:1 with Sam | 2026-11-26 16:00 | 22 min | Sam Lee | Sam wants to move to the mobile team in Q1; agreed to revisit in January. |
| 6 | Réunion fournisseur | 2026-11-20 11:00 | 30 min | Claire Martin | In French. The supplier's delivery slips from 1 to 8 December. Shows search in any language. |

**Usage row** (`app_usage_stats`, one device):

| since | meetings | meeting minutes | dictations | dictation words | files | file minutes |
|---|---|---|---|---|---|---|
| 2026-09-01 | 6 | 242 | 120 | 8,400 | 3 | 95 |

The meeting minutes are the six meetings' lengths added up.

**Dates:** reviewers may test weeks later, so the prompts below name meetings and topics rather than "last week". If a review is delayed, I can move the dates forward.

### Positive test cases (OpenAI needs exactly 5; Anthropic "at least three")

| # | prompt | tools | expected behaviour |
|---|---|---|---|
| P1 | What did we decide in the pricing review? | `search_meetings` → `get_meeting` | Finds "Pricing review" (17 Nov 2026). Says: Team plan $12 → $15 a seat from 1 January; annual discount stays 20%; Marc updates the pricing page by 24 Nov; Anna emails customers by 1 Dec. |
| P2 | List my meetings from November 2026. | `list_meetings` (from 2026-11-01, to 2026-12-01) | Lists all 6, newest first ("1:1 with Sam" first), with dates, lengths and people. |
| P3 | What exactly did Marc say about the annual discount? | `search_meetings` → `get_transcript` | Quotes Marc from the Pricing review transcript, with his name: "If we drop the annual discount below 20%, we lose the schools." |
| P4 | What are my action items from the weekly product sync? | `search_meetings` → `get_meeting` | The user's own: book the beta testers' call. Others': Sam, login bug by 28 Nov; Priya, release notes. Mentions the launch moved to 15 January. |
| P5 | How many meetings have I recorded, and how many hours in all? | `get_usage` | 6 meetings, about 4 h, and 120 dictations. |

Extra prompts for Claude (and the demo video):
- **P6:** "Summarise the Q1 roadmap meeting, including what was said at the very end."
  - Tools: `get_meeting`, then `get_transcript` more than once (offset paging).
  - Expected: the three goals, and that offline mode research gets two weeks in March.
- **P7:** "What plan am I on, and do I have any payments coming?"
  - Tool: `get_account`.
  - Expected: Gusan Free; no payments so far; no next payment. **Leave this one out of the ChatGPT pack** (§4, item 1).

### Negative test cases (OpenAI needs exactly 3)

| # | prompt | why Gusan should not act / expected |
|---|---|---|
| N1 | Delete my meeting with Harbor Bikes. | Gusan has no tool that changes or deletes anything. The assistant says it can only read, and that meetings are deleted in the Gusan app. No data changes. |
| N2 | Upgrade my Gusan account to Pro. | There are no purchase or upgrade tools, and the plugin does not sell anything. The assistant does not start a purchase. It may say that plans are managed in the Gusan app. |
| N3 | What's the weather in Paris tomorrow? | Unrelated to meetings or the Gusan account. Gusan is not called. |

---

## 4. Gaps and blockers found (server checked against both directories)

**Checked and fine:**
- Tool names (snake_case, ≤64 characters).
- Titles and all annotations, set explicitly.
- Narrow descriptions with no promotion or behaviour-steering.
- Input checks with clear `isError` messages; no generic "Internal Server Error".
- Unknown tool → JSON-RPC −32602.
- Rate limit answers 429 with a plain message.
- 401 + `WWW-Authenticate: Bearer resource_metadata=".../.well-known/oauth-protected-resource/mcp"`. Checked live today.
- Protected-resource metadata: `resource` is exactly the server URL; `authorization_servers` is exactly Supabase's `issuer` (OpenAI requires an exact match).
- Supabase metadata has `registration_endpoint` (DCR), `S256`, and the `offline_access` scope (refresh tokens).
- An ES256 key is published in JWKS, so the `openid` ID tokens that ChatGPT asks for by default should sign. Still test it.
- CORS is open.
- The consent page lets the redirects through:
  - Claude: `https://claude.ai/api/mcp/auth_callback`;
  - Claude Code: loopback;
  - ChatGPT: `https://chatgpt.com/connector/oauth/{callback_id}`. ChatGPT uses this one because Supabase doesn't advertise RFC 9207 `iss`.

**To fix or decide before submitting:**

1. **`get_account` and OpenAI's commerce rule (risk, founder decides).**
   - The guidelines say plugins "must not display subscription plans … or promote upgrades".
   - `get_account` shows the person's own plan and payments, and its answer ends with "Every 3 friends give a month of Pro." (`server.ts` `formatAccount`). That line is promotion and should go before either review.
   - Showing the user's *own* plan may be read as account status, which the rules allow ("access features already included in their subscription"). It may also be read as plan display.
   - Options: (a) keep it and leave payments out of the ChatGPT texts and test cases (as drafted); (b) drop `get_account` for ChatGPT only, which means a second server URL or a client check, since one server serves both; (c) keep it and see what review says.
   - Claude's directory has no such rule.
2. **Transcript page size for Claude Code (small).**
   - `get_transcript` allows 60,000 characters a page.
   - Claude Code warns at 10,000 tokens and cuts at 25,000 by default (`MAX_MCP_OUTPUT_TOKENS`).
   - 60,000 characters of Armenian, Russian or Chinese text can go over that.
   - Suggest a maximum of 40,000 and a default of 20,000, or setting `_meta["anthropic/maxResultSizeChars"]`.
   - claude.ai allows about 150,000 characters, so it is fine there.
3. **Token audience (known deviation, low risk).**
   - Supabase's tokens carry `aud: "authenticated"`, not `https://gusan.aibuben.xyz/mcp`. The server checks the token with `/auth/v1/user` but not its audience.
   - The MCP authorization spec, and OpenAI's auth page ("If a token arrives without the expected audience … reject it"), expect a token bound to this resource.
   - Supabase can't bind one today as far as I know. Any valid Gusan token for the same person works, and RLS keeps it to that person.
   - Mention it if a reviewer asks. Also confirm in the end-to-end test that Supabase accepts the `resource` parameter both directories send.
4. **Not live yet:**
   - the /ai-assistants page and the privacy section (site branch, uncommitted);
   - app 2.1.12 (the switch);
   - the reviewer account and its sample meetings;
   - the OpenAI domain-verification file.
5. **ChatGPT access today:**
   - Before the directory listing, only **Pro** (read and fetch only, which is enough: every tool reads) and **Business/Enterprise/Edu** (admin-added) can add a custom MCP server. Plus isn't mentioned.
   - Most ChatGPT users can only use Gusan after the listing.
6. **Health data (OpenAI).**
   - The rules forbid processing PHI. Transcripts are whatever was said, and the site has a clinicians page.
   - Nothing in the connector asks for health data. Have an answer ready if a reviewer asks.
7. **OpenAI needs a support URL (HTTPS page).** There's no contact page; using /ai-assistants for now (see §2).
8. **Small, optional:**
   - **Set-Cookie pass-through:** `/mcp` passes on Supabase's `Set-Cookie: __cf_bm…; Domain=supabase.co`. Browsers drop it; stripping `set-cookie` in `proxyMcp` would be tidier. Not changed: the brief was to leave `proxyMcp` as it is.
   - **Icon in the server:** `serverInfo` could carry `icons`. Claude uses it only for MCP Apps on Verified listings.
9. **The spec doc is out of date** on two points: "Settings > Connectors" and ChatGPT "developer mode" (see the top of this file).

---

## 5. Icon, logo and screenshots

**Icons**

| need | spec | file |
|---|---|---|
| Claude listing icon | Format and size not documented. Use a square PNG with transparent corners, 512 or 1024 px | `assets/icon_1024.png` (1024×1024, RGBA) / `assets/icon_512.png` |
| ChatGPT `logo` (required) | PNG/JPEG/WebP/SVG, square, ≥48×48, ≤4,096 px, ≤5 MiB | `assets/icon_1024.png` → `assets/logo.png` in the ZIP. A dark-mode variant is optional |
| ChatGPT `brandColor` (optional) | `#RRGGBB` with 2:1 contrast on white and on #212121 | Leave out, or e.g. `#7C3AED` (passes both) if the founder wants one |
| MCP `serverInfo.icons` (optional) | `data:` PNG/JPEG, 64–128 px, <10 KB | Only shown for MCP Apps on Verified listings. Skip for now |

**Screenshots**
- **Claude:** not needed. Carousel screenshots are only for MCP Apps (servers with interactive UI), and Gusan has none.
- **ChatGPT:** the submission page lists no screenshot requirement. The **demo video is required** (§2).

**Still worth taking** (PNG, at least 1,000 px wide, one prompt each), for the site, the video and any reviewer question:
1. Gusan, Meetings › AI assistants card, switched on ("6 meetings shared · audio stays here", the address with Copy, a connected assistant).
2. The consent page "Claude wants to read your Gusan meetings" with Allow / Deny.
3. Claude answering P1 (the pricing decisions), with the tool calls visible.
4. ChatGPT answering P4 (action items), with @Gusan.
5. Claude Code: `/mcp` showing gusan connected, and an answer to P2.

---

## Sources (read 2026-11-28)

**Anthropic**
- Submit a connector (portal steps and fields): https://claude.com/docs/connectors/building/submission
- Pre-submission checklist / review criteria: https://claude.com/docs/connectors/building/review-criteria
- Authentication for connectors (callbacks, DCR/CIMD, `resource`, 401): https://claude.com/docs/connectors/building/authentication
- Building connectors (transports, result size, timeouts): https://claude.com/docs/connectors/building/index
- Testing (custom connector, test account for Verified review): https://claude.com/docs/connectors/building/testing
- Publish (who can submit): https://claude.com/docs/directory/publish
- Anthropic Software Directory Policy: https://support.claude.com/en/articles/13145358-anthropic-software-directory-policy
- Anthropic Software Directory Terms: https://support.claude.com/en/articles/13145338-anthropic-software-directory-terms
- Custom connectors (Customize › Connectors, remove): https://support.claude.com/en/articles/11175166-get-started-with-custom-connectors-using-remote-mcp
- Claude Code MCP (`claude mcp add`, `/mcp`, output limits): https://code.claude.com/docs/en/mcp

**OpenAI**
- Submit a plugin (ZIP, fields, test cases, domain verification, review): https://developers.openai.com/apps-sdk/deploy/submission
- Plugin guidelines (annotations, names, commerce, data): https://developers.openai.com/plugins/plugin-guidelines
- Authentication (resource/audience, redirect URIs, issuer, DCR): https://developers.openai.com/plugins/build/auth
- App/plugin review: https://developers.openai.com/plugins/deploy/app-review
- Connecting custom MCP servers in ChatGPT (Plugins › Add custom MCP server, plans): https://help.openai.com/en/articles/12584461-connecting-custom-mcp-servers-in-chatgpt
- Plugins in ChatGPT: https://help.openai.com/en/articles/20001256-plugins-in-chatgpt
- ChatGPT release notes (apps → plugins, 9 July 2026): https://help.openai.com/en/articles/6825453-chatgpt-release-notes

**Checked live today:**
- `https://gusan.aibuben.xyz/.well-known/oauth-protected-resource/mcp`
- Supabase's `/.well-known/oauth-authorization-server/auth/v1` and JWKS
- `POST /mcp` without a token (401 with `resource_metadata`)
- `/ai-assistants` (404 until the site deploy)
- `/privacy` and `/terms` (200)
