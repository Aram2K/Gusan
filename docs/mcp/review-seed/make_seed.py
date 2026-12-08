"""Sample data for the reviewer account review@aibuben.xyz (docs/mcp/submission-pack.md, section 3).

    python make_seed.py        (stdlib only)

writes review-seed.sql next to this file: one transaction, run as service role, that replaces the reviewer account's
cloud_meetings and app_usage_stats rows with six fictional "Bluefin" meetings and one usage row, shaped the way the app
fills them (meeting_cloud.row / usage_stats). It prints each transcript's length and the checks it made.

Running the SQL writes to the live database: only with the founder's OK.

Everything here is made up: the company, the people, the numbers. The test prompts in the submission pack must find
their answers in this data (checked at the end of main()).
"""
import hashlib
import json
import random
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
OUT = HERE / "review-seed.sql"
EMAIL = "review@aibuben.xyz"
DEVICE = "review-seed"
# Every meeting is in November 2026, when Paris is on winter time (UTC+1, from 25 Oct 2026 to 28 Mar 2027). Only the
# content hash uses this; the SQL converts with "at time zone 'Europe/Paris'".
PARIS_WINTER = timezone(timedelta(hours=1))
WINTER = (datetime(2026, 10, 25, 3, 0), datetime(2027, 3, 28, 2, 0))

SPEAKERS = {
    "Y": "You",
    "A": "Anna Petrova",
    "M": "Marc Dubois",
    "S": "Sam Lee",
    "P": "Priya Shah",
    "J": "Jordan Ellis",
    "C": "Claire Martin",
}


class Talk:
    """A transcript being written: paragraphs "Name: what was said" (as meeting_cloud.transcript_text makes them),
    separated by a blank line. Two turns in a row by one speaker become one paragraph."""

    def __init__(self):
        self.turns = []

    def say(self, code, text):
        who = SPEAKERS[code]
        text = " ".join(text.split())
        if self.turns and self.turns[-1][0] == who:
            self.turns[-1][1] += " " + text
        else:
            self.turns.append([who, text])

    def block(self, text):
        """Lines "X: what was said", X a SPEAKERS code."""
        for line in text.strip().splitlines():
            line = line.strip()
            if not line:
                continue
            code, sep, said = line.partition(": ")
            if not sep or code not in SPEAKERS:
                raise ValueError("not a turn: %r" % line[:80])
            self.say(code, said)

    def last_speaker(self):
        return self.turns[-1][0] if self.turns else ""

    def text(self):
        return "\n\n".join("%s: %s" % (who, said) for who, said in self.turns)


def transcript(block):
    t = Talk()
    t.block(block)
    return t.text()


def md(text):
    return text.strip() + "\n"


# ── 1. Pricing review ───────────────────────────────────────────────────────────
M1_TRANSCRIPT = """
Y: Morning, both. Can you hear me all right? I'm on the train wifi, so shout if I freeze.
A: Loud and clear. Marc is just joining.
M: Hi, sorry, the call before this one ran over. I have the spreadsheet open, I'll share it in a second.
Y: No rush. So, the goal for today. We said in the roadmap meeting that we'd settle the Team plan price before the end of November, so that billing has something fixed to build against. I'd like to leave this call with a number, a date and an answer on the annual discount.
A: And who tells customers what, and when. That's the bit that always gets left for later.
Y: Yes, that too. Let's make sure we get to it.
M: Okay, sharing now. Can you see the tab called "Team seats"?
Y: Yes, got it.
M: So this is where we are. Team is twelve dollars a seat a month, and it has been since we launched it two years ago. Since then we've shipped shift swaps, the approvals flow, the reporting tab and calendar sync. On the right are the five tools we lose deals to most often. The cheapest is fourteen, the median is about sixteen, and two of them are eighteen or more if you want anything close to our reporting.
A: The eighteen-dollar ones are the ones the bigger schools compare us with, for what it's worth.
M: Right. So my proposal going in is sixteen, which puts us at the median.
Y: What did the October survey say? We had the question about value in there.
M: Two hundred and eleven answers. Sixty-two percent said Team is good or very good value, nineteen percent said fair, and most of the rest skipped it. The handful who said it's expensive are almost all very small teams, three to five seats.
A: That matches what I hear on calls. The small teams feel every dollar. The schools hardly ever talk about the seat price. They talk about the yearly total, and whether it fits the budget line they got approved in the spring.
Y: So what does sixteen do to a small team?
M: A five-seat team goes from sixty a month to eighty. That's a thirty-three percent jump. At fifteen it's seventy-five, so twenty-five percent.
A: I'd be a lot more comfortable at fifteen. Twenty-five percent is already a conversation. At thirty-three I think we'd see the small accounts leave in February and March, when the first invoices land.
Y: Do we have anything harder than the survey on how sensitive they are?
M: Only the test from last spring, when we showed fourteen dollars to new sign-ups for three weeks. Trial-to-paid went from 18.4 to 17.1 percent. Honestly, with that sample it's close to noise.
Y: Okay. And in revenue, fifteen against sixteen?
M: On today's base, if nobody leaves, fifteen is about plus twenty-four percent on Team revenue and sixteen is plus thirty-two. If sixteen costs us an extra three percent of the small teams, the gap closes to about five points.
A: And we spend the first quarter answering angry emails.
M: That too.
Y: I'm leaning towards fifteen. It's still under the cheapest competitor, it's an easy story after everything we shipped this year, and small teams don't feel singled out. Marc, can you live with fifteen?
M: I can. I'd rather raise it once, properly, than twice, but fifteen is defensible. We can look at it again in a year, when the mobile app is out and there's more in the plan.
Y: Good. So Team goes from twelve to fifteen dollars a seat. From when?
A: The first of January. It's clean, it matches how our customers think about budgets, and it gives us a month to tell people properly.
M: The first works for me. On the billing side it's one price change in Stripe on the thirty-first. Sam confirmed that last week.
Y: Then that's decided: fifteen dollars a seat from 1 January. Now the annual discount, which I think is the harder part.
A: So my thinking was, if the monthly price goes up anyway, we could make the annual discount a bit smaller, say fifteen percent. Annual customers still get a good deal, and we close some of the gap between annual and monthly revenue.
M: I really don't like that.
Y: Go on.
M: Look at who is on annual. I pulled it this morning: seventy-one percent of annual seats are schools or school districts. They pay once a year, from a budget that was approved months before, and what got us approved in most of them was the twenty percent. Several of them told Anna that directly.
A: That's true. Saint Brendan's said it in so many words: the twenty percent is what got it through their board.
M: If we drop the annual discount below 20%, we lose the schools. Maybe not all at once, but at renewal they'll open the spreadsheet again, and every competitor offers twenty off for paying yearly. We'd be the only one at fifteen.
Y: So for that segment the discount isn't a lever, it's table stakes.
M: Exactly. And the schools are our best retention. Ninety-four percent of them renew. I don't want to put that at risk for a few points of margin.
A: Fair enough. I was mostly looking at the gap, but I agree the schools matter more. Let's keep it at twenty.
Y: Okay. The annual discount stays at 20%. So annual Team is fifteen times twelve, minus twenty percent, which is a hundred and forty-four dollars a seat a year.
M: A hundred and forty-four, yes. Up from a hundred and fifteen twenty.
Y: And the people who are already on annual?
A: I'd keep them on their current price until their renewal date. Changing the price of something they've already paid a year for is asking for trouble, and some of the school contracts actually say the price is fixed for the term.
M: Agreed. They move to the new price at renewal, with the twenty percent still applied.
Y: And monthly customers move on 1 January.
A: Yes, with at least a month's notice. That's why I want the email out by the first of December.
Y: Good. Starter stays as it is?
M: Starter stays at six dollars. We said we'd look at Starter on its own in the spring. It's a different audience, mostly teams of two or three who only need the rota.
A: Please don't touch Starter in the same email. One change at a time.
Y: Agreed. What about the nonprofit rate? We give sports clubs and charities thirty percent off today.
M: I'd keep the thirty percent and let it apply to the new price. It's a small group, about sixty teams, and they bring us a lot of word of mouth.
A: Fine by me.
Y: Okay, nonprofits stay at thirty percent off. Now, the pricing page. Marc, what has to change?
M: The Team card, the comparison table, the FAQ entry about paying yearly, and the seat calculator. And the help article on how billing works, which still has the old screenshots. The copy is the easy part. The calculator needs Sam for about an hour.
Y: When can it be ready?
M: I'll have the pricing page updated by the twenty-fourth. That's next Tuesday. The page will show fifteen dollars with a line that says the new price applies from 1 January, and that anyone on a yearly plan keeps their price until renewal.
Y: The twenty-fourth works. Anna, your email should go after the page is live, right? So the link points at the right thing.
A: Yes. Page first, email after. I'll email customers by the first of December at the latest. Probably the thirtieth, a Monday, so people see it at the start of the week.
Y: Who gets it?
A: Every Team account owner and billing contact. One version for monthly customers, one for annual. The annual one says your price doesn't change until your renewal date, and gives them the date.
M: Can you put the actual amount in? "From January your invoice will be X." People hate doing the maths themselves.
A: I can pull it per account from Stripe, yes. It's a mail merge, not a problem.
Y: And what do we say about why?
A: Short and honest. The price hasn't changed in two years, here's what we've added since, here's the new price, here's when. No "exciting news".
M: Please, no "exciting news".
Y: Agreed. Anything for people in the middle of a trial?
A: Trials that convert before the first are on a monthly plan, so they move on 1 January like everyone else. I'll add a line to the trial emails so it isn't a surprise.
M: And sales has three open quotes for schools at the old price. Those we honour, I assume.
Y: Yes. Anything quoted before today, we honour at the old price for the first year.
M: Good, I'll tell them.
A: One thing I'd like us to agree on is what support says when someone pushes back. Because someone will.
Y: What do you suggest?
A: We explain once, we point at the yearly plan, and if it's a small team that's really struggling, I can give them three months at the old price. Not more, and not by default.
M: As long as it's not on the website, I'm fine with that.
Y: Okay, three months at the old price as a goodwill option, Anna's call, case by case. Let's not write it down anywhere public.
A: Got it.
Y: One more thing, and I'm typing it now so I don't forget. VAT. Our EU customers pay VAT on top of the seat price, and I'm not sure how finance handles it when the price changes mid-term, or when seats are added. I'll ask finance about EU VAT on seats.
A: Good, because I get that question every time someone adds seats in the middle of a month.
M: I don't think it changes the page. The page shows prices without VAT anyway.
Y: Right, but I'd like to know before Anna's email goes out, in case there's something we should say.
A: Yes, if there's anything about VAT, I want it in the email, not in a follow-up.
Y: Okay. Let me read back what we have. Team goes from twelve to fifteen dollars a seat from 1 January. The annual discount stays at 20%. Annual customers keep their current price until renewal. Quotes already sent are honoured. Nonprofits keep thirty percent off. Marc updates the pricing page by the twenty-fourth. Anna emails customers by 1 December. And I ask finance about VAT on seats.
M: That's everything.
A: Yes. I'll send you both the email draft on Thursday, so you have a few days to look at it.
Y: Perfect. Thanks, both. That was quicker than I expected.
M: Thanks. Bye.
"""

M1_NOTES = """
## Summary
You, Anna Petrova and Marc Dubois met to set the Team plan's price for next year. Marc compared today's $12 a seat with the five competitors Bluefin loses deals to most (the cheapest at $14, the median about $16) and proposed $16; Anna argued for $15, because a bigger jump would push small teams to leave. The team decided on $15 a seat from 1 January. Anna suggested a smaller annual discount, but Marc pointed out that 71% of annual seats are schools, for whom the 20% is what gets the plan approved, so it stays at 20%. Customers on an annual plan keep their price until renewal, and the change is announced on the pricing page first, then by email.

## Key decisions
- The Team plan goes from $12 to $15 a seat a month from 1 January (about +24% Team revenue if nobody leaves).
- The annual discount stays at 20% (annual Team: $144 a seat a year): schools are 71% of annual seats and would leave at renewal if it dropped.
- Customers on an annual plan keep their current price until their renewal date; monthly customers move on 1 January.
- Quotes sent before the meeting are honoured at the old price for the first year.
- The nonprofit rate stays at 30% off and applies to the new price.
- Starter stays at $6 a seat and is not part of this change.

## Action items
- [ ] Update the pricing page (Team card, comparison table, FAQ, seat calculator, billing help article) with the new price and its start date (Owner: Marc Dubois, Due: 24 November)
- [ ] Email every Team account owner and billing contact about the change, with their own new amount (Owner: Anna Petrova, Due: 1 December)
- [ ] Send the email draft to You and Marc (Owner: Anna Petrova, Due: Thursday)
- [ ] Ask finance about EU VAT on seats (Owner: You)
- [ ] Tell sales that the open school quotes are honoured at the old price (Owner: Marc Dubois)

## Open questions
- How EU VAT applies to seats when the price changes mid-term or seats are added mid-month (to check with finance before the email goes out).

## Discussion
### Why $15 and not $16
- In the October survey (211 answers), 62% call Team good or very good value; the few who find it expensive are teams of 3-5 seats.
- A five-seat team pays $75 instead of $60 at $15 (+25%), and $80 at $16 (+33%).
- Last spring's $14 test moved trial-to-paid from 18.4% to 17.1%, close to noise.
### The annual discount
- Anna proposed 15% to narrow the gap between annual and monthly revenue.
- Marc warned that going below 20% would cost the schools at renewal: they renew at 94%, and every competitor offers 20% for paying yearly.
### Telling customers
- The pricing page goes live first and the email after, so its link is right; two versions (monthly and annual), each with the account's own new amount.
- Short and plain: no change in two years, what was added, the new price, the date.
- Support may give a small team that is struggling three months at the old price, case by case, never published.
"""

M1_MY_NOTES = "Ask finance about EU VAT on seats."


# ── 2. Weekly product sync ──────────────────────────────────────────────────────
M2_TRANSCRIPT = """
Y: Morning. Let's get going, we've got twenty-five minutes and the launch is the main thing today.
P: Morning. I've put the agenda in the doc: beta status, the launch date, release notes, support, and anything else.
S: Hi all. Sorry, my camera's off, the office network is doing something odd this morning.
A: Hi. I have a hard stop at ten, just so you know.
Y: Noted. Priya, the beta first.
P: So, the beta. Sixty-four testers have the app, and forty-one opened it last week, which is better than I expected for week five. The feedback is mostly positive. The rota view and shift swaps get the most praise. The top complaints are being logged out, the month view loading slowly, and shift colours that are too similar in dark mode.
Y: Being logged out. Is that the bug Sam mentioned on Friday?
S: Yes. That's the big one. So what's happening is this. When the app has been in the background for more than an hour, the access token has expired, and when the phone wakes up the app fires two or three requests at once. Each of them tries to refresh the token. The first refresh works, the server rotates the refresh token, and the second and third requests arrive with the old refresh token, which is now invalid. The server treats that as a possible stolen token and signs the person out everywhere.
A: That explains the tickets. People say it happens "every morning".
S: Exactly, every morning, because the app sat there overnight. On Android it's worse, because the system wakes the app more often in the background.
Y: How long to fix?
S: The fix itself isn't huge. In the app we queue requests while a refresh is running, and on the server we accept the previous refresh token for a short grace window, thirty seconds, which is what most providers do. Then it needs testing on both platforms with real phones left overnight, which is the slow part. I can have the login bug fixed by the twenty-eighth. Kofi has agreed to run the overnight tests.
Y: The twenty-eighth is a Saturday.
S: I know. The fix gets merged on Thursday, and Kofi's overnight runs are Thursday night and Friday night. By the twenty-eighth we'll know it's fixed, not just think so.
P: Which brings us to the launch date.
Y: Go on.
P: We said 7 January. To make that, we need a release candidate by 10 December, so there's time for App Store review before Apple's holiday break. With the login fix landing at the end of this week and a week of testing after it, the candidate realistically slips to the fourteenth or fifteenth. Then the review falls right in the holiday period, and if Apple rejects us for anything, there's no time to fix it before the seventh.
A: And honestly, launching to schools on the seventh is tight anyway. A lot of them go back on the sixth or the seventh. The first days back are chaos, nobody is installing a new app.
Y: So what do you propose?
P: Move the launch to 15 January. That gives us the candidate around the fifteenth of December, the review before the break, a week of buffer in January if something comes back, and the schools are settled by then.
S: The fifteenth works much better for me. I'd rather not be fixing review issues on New Year's Eve.
Y: Marc isn't here. Does marketing lose anything?
P: I spoke to him yesterday. The launch email and the blog post aren't tied to a date yet. He said a week later is fine, actually better, because the email about the new Team price goes out at the start of December and he didn't want the two too close together.
A: Support is happier with the fifteenth too. The help articles will be finished, and the holiday backlog cleared.
Y: Okay. Then the mobile app launch moves to 15 January. Let's be clear everywhere that it's the fifteenth now.
P: I'll update the roadmap doc and the beta channel today.
Y: Good. What else from the beta? The month view being slow.
S: That one's on the API. The month view asks for every shift with all its details. For a school with two hundred staff that's a few thousand shifts. I want a lighter endpoint that sends only what the grid needs, and the details when you open a shift. It's a few days of work, it can go in the release after launch.
P: I agree. It's slow, but it works, and the week view is what people use every day.
Y: Fine, after launch. And the dark mode colours?
P: Iris has new colours, I saw them on Friday. They're better. It's a small change, it'll be in the next beta build.
Y: Okay. Release notes next. Priya?
P: Yes, I'll write the release notes. Two versions: the short text for the App Store and Google Play, which has a character limit, and a longer post for the help centre and the email. I'll share a draft next week.
Y: Keep the store text plain. What the app does, not adjectives.
P: That's the plan. "See your shifts, swap shifts, get a notification when your rota changes." That kind of thing.
A: Can the help centre version say clearly what's not in the app yet? Clock-in, for example. People will ask.
P: Yes, a short "not in the app yet" section. Good idea.
Y: Anna, support.
A: Support is fine. Tickets are down a little from October, mostly because the calendar sync fix went out. What's still coming in: logins on mobile, which is Sam's bug, invoices, and two schools asking about the new Team price already, because they heard it from sales.
Y: Already?
A: Only two, and they're both on yearly plans, so I told them their price doesn't change until renewal. They were fine. The email is drafted, it goes out next Monday.
Y: Good. One more thing on the beta. I'd like to hear from the testers directly before launch, not only through the feedback form. A call with the most active ones, ten or twelve people, an hour, early December.
P: That would be really useful. The most active testers are at the top of the beta dashboard, you can pick from there.
Y: Then I'll book the beta testers' call. I'll aim for the first week of December, so whatever we hear can still go into the release candidate.
A: Can I join? Half of them are customers I talk to anyway.
Y: Of course. Sam, you too if you can, at least for the first half. Hearing them describe the logout thing will be useful.
S: Sure, as long as it's not on the twenty-eighth.
Y: It won't be. Okay, anything else?
S: Just that I'm off on Monday the thirtieth, it's in the calendar.
P: Nothing from me.
A: Nothing. I have to drop in a minute.
Y: Then let me sum up. The launch moves to 15 January. Sam fixes the login bug by the twenty-eighth, with Kofi testing overnight. Priya writes the release notes and shares a draft next week. I book the call with the beta testers for early December. The month view fix goes after launch, and the dark mode colours are in the next beta build.
P: That's it.
Y: Thanks, everyone.
"""

M2_NOTES = """
## Summary
The weekly product sync covered the mobile app beta, the launch date, the release notes and support. Priya Shah reported 64 beta testers, 41 of them active last week; the main complaint is being logged out, which Sam Lee traced to several requests refreshing the sign-in token at once after the app has been in the background. Because the login fix and its testing push the release candidate to mid-December, too close to Apple's holiday break, the team moved the mobile app launch from 7 January to 15 January. Anna Petrova said support is steady, and You will hold a call with the most active beta testers before launch.

## Key decisions
- The mobile app launch moves from 7 January to 15 January: the release candidate can't be ready by 10 December, and schools are back and settled by the 15th.
- The faster month view goes in the first release after launch, not before.
- Iris's new dark mode shift colours go into the next beta build.

## Action items
- [ ] Fix the login bug (token refresh after the app has been in the background), with Kofi's overnight tests on real phones (Owner: Sam Lee, Due: 28 November)
- [ ] Write the release notes: the short store text and a longer help centre version with a "not in the app yet" section; share a draft (Owner: Priya Shah, Due: next week)
- [ ] Book the call with the most active beta testers, early December (Owner: You)
- [ ] Update the roadmap doc and the beta channel with the new launch date (Owner: Priya Shah, Due: today)

## Discussion
### Beta status
- 64 testers, 41 opened the app last week (week five of the beta).
- Most praised: the rota view and shift swaps. Complaints: being logged out, a slow month view, dark mode shift colours too alike.
### The login bug
- After an hour in the background the token has expired; two or three requests refresh it at once, the later ones use a rotated refresh token, and the server signs the person out everywhere.
- Fix: queue requests during a refresh in the app, and a 30-second grace window for the previous refresh token on the server; merged Thursday, tested overnight Thursday and Friday.
### Launch date
- 7 January needed a release candidate by 10 December; it would slip to about 15 December, into Apple's holiday period.
- Marc is fine with a week later: it keeps the launch away from the Team price email in early December.
### Support
- Tickets are slightly down from October after the calendar sync fix; still coming in: mobile logins, invoices, and two schools asking about the new Team price.
- Sam is off on Monday 30 November.
"""

M2_MY_NOTES = "Beta call: 10-12 most active testers, 1 h, first week of Dec. Invite Anna + Sam."


# ── 3. Harbor Bikes onboarding call ─────────────────────────────────────────────
M3_TRANSCRIPT = """
A: Hi Jordan, thanks for making time. Can you hear us?
J: Yes, hi Anna. Hi. Sorry about the noise, I'm in the back of the Riverside shop, there's a delivery coming in.
Y: No problem at all, thanks for joining. I look after the product at Bluefin. Anna asked me to come along because you had some questions about the setup.
J: Great, yes, I do.
A: So, the plan for today: we'd like to hear how the first two weeks of the trial have gone, what's working and what isn't, and then go through what you'd need before you can roll it out to all the shops. Is that okay?
J: Perfect. So, quick background for you. Harbor Bikes has six shops, four in the city and two on the coast that are mostly seasonal. About forty-eight staff in winter, closer to seventy in summer. Mechanics, sales, and a few people doing rentals at the coast shops. Until now we've done the rota in a shared spreadsheet, and every shop manager has their own version of it, which is how we ended up here.
Y: The classic.
J: Exactly. Somebody swaps a Saturday by text message, the spreadsheet doesn't know, and then two mechanics turn up and nobody's on the till.
A: And so far you've set up the Riverside shop and the Old Town shop in Bluefin, right?
J: Yes, those two, about nineteen people. The managers like it. The swaps are the big thing, honestly. People ask for a swap in the app, the manager approves it, and the rota is right. And the staff like seeing their shifts on their phones.
Y: Good to hear. What's not working?
J: Two things, mainly, and they're the reason I can't roll it out to the other four shops yet. The first is sign-in. We moved everyone to Google Workspace last year, every staff member has a Harbor email, and our rule is that every tool uses Google sign-in. When someone leaves, we turn off their Google account and they're out of everything. With Bluefin right now they have a separate password, so if someone leaves, a manager has to remember to remove them.
Y: So you need single sign-on with Google.
J: Yes. Single sign-on, and when we turn someone off in Google, they lose access to Bluefin too. My boss is quite firm on that one. It came out of a bad experience with a former employee and the till system.
A: Single sign-on with Google Workspace is included in Team. You set it up in the admin settings: you connect your Google domain, and then you can make Google the only way to sign in for your organisation.
J: Oh, it's already there? I didn't find it.
A: It's under Settings, then Security. Only the account owner sees it, which is probably why. Who's the owner on your account right now?
J: I think it's me. I created it.
A: Then you should see it. I'll send you the setup guide after the call. It's about ten minutes of work if you have admin access to Google Workspace.
J: I don't, our IT person does. That's Nadia, she works for us two days a week.
Y: Then the guide should go to Nadia too. And on the second part, people who are turned off in Google: once single sign-on is on, they can't sign in to Bluefin anymore, because the sign-in goes through Google. Their account in Bluefin stays, they just can't use it, and their name stays on past rotas, which is what you'd want for the history.
J: That's fine. As long as they can't get in.
Y: We're also working on removing them automatically, with SCIM, but that won't be before spring, so I don't want to promise it.
J: Understood. Not being able to sign in is the important part.
A: What's the second thing?
J: Payroll. Our payroll is done by an outside company, and they want the hours every two weeks as a CSV file. Right now the manager at each shop adds up the hours from the spreadsheet and sends them over, and it's always late and always wrong somewhere. If Bluefin knows who worked which shifts, I want to export that as a CSV and send it to them.
Y: There's a CSV export of hours in the reports tab. It gives you one line per person per shift, with the start, the end, the break and the total. The question is whether it fits what your payroll company needs. Do you know what format they want?
J: They sent me a template. It has the employee number, the name, the total hours for the period, the overtime hours, and a column for the shop, a cost centre code.
Y: So one line per person per period, not per shift. With an employee number and a cost centre.
J: Yes, exactly.
Y: Okay. Today the export is per shift, and it doesn't have the employee number or a cost centre. There's a custom field on staff profiles, so you could keep the employee number there. The totals per period and the cost centre per shop are the gap.
J: Right.
Y: Let me be straight about where that stands. A summary export, one line per person, is something several customers have asked for, and it's close to the top of our list. I'd like to see your payroll template before I promise anything, so we build the right thing. If it's what I think it is, it's a few days of work for us.
J: I can send you the template today. I'll take out the real numbers.
A: That would be great. Send it to me and I'll pass it on.
J: The other thing is timing. Our trial ends on 5 December, right?
A: That's right, the fifth.
J: So I need to be able to tell my boss by then whether we're going ahead. If single sign-on works and there's a credible answer on payroll, I think it's a yes.
Y: Then let's do this. You and Nadia set up single sign-on this week or early next week with Anna's guide. I look at your payroll template and come back to you with what we can do. And we do a follow-up demo before your trial ends, where we show you single sign-on working on your account and the export, and you can bring your boss.
J: That sounds good. When?
A: How about Wednesday 2 December? That leaves you a few days before the trial ends.
J: The second works. Mornings are better, the shops are quiet until eleven.
A: Ten o'clock on the second, then. I'll send the invite to you, and to Nadia if you like.
J: Yes please. And my boss, Daniel. He'll want to see the payroll part.
A: Will do.
Y: A few other questions while I have you. How do your coast shops work in winter? You said they're seasonal.
J: They're open at weekends only from November to March, with two or three people each. In summer they're open every day with twelve or fifteen people. In Bluefin I'd want to keep them as separate locations, so the staff only see their own shop.
Y: That works today. Each location has its own rota, and staff can belong to one or several.
J: Some of the mechanics work in two shops. That's fine?
Y: That's fine. They see both rotas, and a manager gets a warning if someone is booked in two places at once.
J: Nice. Oh, and the seasonal staff. In summer we take on about twenty students. Do we pay for them in winter?
A: You pay for active seats. If you remove them in September, you stop paying for them from the next month. Their history stays.
J: Okay. And if they come back next summer?
A: You invite them again and their history is still there.
J: Good. That was going to be my boss's first question.
Y: Anything else that annoys the managers so far? Small things count.
J: The notifications. One of the managers said she gets an email for every swap request and it's too much. She'd rather get one in the morning.
Y: There's a daily summary setting under notifications. I'll make sure Anna's guide mentions it.
A: I'll add it.
J: And it would be nice to print the rota. The mechanics like a printed rota on the wall in the workshop.
Y: There's a print view on the web, in the week view, top right. It fits a week on one page.
J: Ha, okay. I clearly need to click around more.
A: That's what we're here for.
Y: Let me sum up so we're on the same page. You need single sign-on with Google Workspace before you roll out to all six shops, and a CSV export your payroll company can use. Anna sends you and Nadia the setup guide today. You send us the payroll template. I come back to you on the export. We meet again for a demo on 2 December at ten, with Daniel. And the trial ends on 5 December.
J: That's it. Thanks, both of you, this was really helpful.
A: Thank you, Jordan. Talk soon.
"""

M3_NOTES = """
## Summary
Onboarding call with Jordan Ellis of Harbor Bikes, two weeks into their trial, with Anna Petrova and You. Harbor Bikes has six shops and about 48 staff in winter (about 70 in summer); two shops (19 people) are set up in Bluefin, and the managers like shift swaps and seeing the rota on their phones. Two things block the rollout to the other four shops: they need single sign-on (SSO) with Google Workspace, and a CSV export of hours their payroll company can use. SSO is already included in Team and Anna sends the setup guide; the export needs a per-person summary, which You will look at with Harbor's payroll template. Their trial ends on 5 December, and a follow-up demo is set for 2 December.

## Key decisions
- Harbor Bikes sets up SSO with Google Workspace during the trial, with Anna's guide.
- A follow-up demo on 2 December at 10:00, before the trial ends on 5 December, with Jordan, Nadia and Daniel.
- The two coast shops stay separate locations, so their staff see only their own shop.

## Action items
- [ ] Send the SSO setup guide, with the daily summary notification setting, to Jordan and Nadia (Owner: Anna Petrova, Due: today)
- [ ] Send the payroll CSV template, without the real numbers (Owner: Jordan Ellis, Due: today)
- [ ] Set up SSO with Google Workspace (Owner: Jordan Ellis, Due: early next week)
- [ ] Look at the payroll template and come back on a per-person summary export (Owner: You)
- [ ] Send the invite for the demo on 2 December at 10:00 to Jordan, Nadia and Daniel (Owner: Anna Petrova)

## Open questions
- Whether Bluefin can offer a CSV export with one line per person per period, employee numbers and a cost centre per shop before the trial ends.

## Discussion
### How the trial is going
- The Riverside and Old Town shops (about 19 people) are live; swaps approved in the app keep the rota right, which the shared spreadsheet never did.
### Single sign-on
- Harbor's rule: every tool uses Google sign-in, so turning off a Google account locks the person out everywhere.
- SSO is under Settings > Security and only the account owner sees it; Nadia (IT, two days a week) has the Google admin access.
- Removing people automatically (SCIM) is not before spring; it was not promised.
### Payroll export
- Payroll wants, every two weeks, one line per person: employee number, name, total and overtime hours, and the shop's cost centre.
- Today's export is one line per shift with no employee number or cost centre; the number can live in a custom profile field.
### Seasonal staff and seats
- About 20 summer students: seats are paid while active; removed in September, they are no longer billed from the next month and keep their history.
### Small things
- A manager finds an email per swap request too much: there is a daily summary setting.
- The mechanics want a printed rota: the web week view has a print view.
"""

M3_MY_NOTES = """Harbor: 6 shops, ~48 staff (70 in summer). 2 shops live.
Google Workspace SSO = must have. IT = Nadia (2 days/wk).
Payroll CSV: 1 line per person per period + employee no + cost centre. Get their template.
Trial ends 5 Dec. Demo 2 Dec 10:00 with Daniel (boss)."""


# ── 5. 1:1 with Sam ─────────────────────────────────────────────────────────────
M5_TRANSCRIPT = """
Y: Hey Sam. How's your week going?
S: Hey. Busy, but good. The login fix got merged this morning, so I'm feeling better than I was on Monday.
Y: That's great. Kofi's running the overnight tests?
S: Tonight and tomorrow night. If both nights are clean, we're done by Saturday, like I said.
Y: Brilliant. Thanks for pushing on that. I know it wasn't a fun one.
S: It was actually quite satisfying once I found it. The worst part was the two days before I found it.
Y: Ha, always. And the testers' call is booked for next Thursday, by the way. Twelve people said yes. You're welcome to join for the first half.
S: I'll be there. I want to hear whether anyone still gets logged out after the fix.
Y: Good. Okay, this is your time. What do you want to talk about?
S: So, there's something I've been thinking about for a while, and I'd rather say it now than in January. I'd like to move to the mobile team in Q1.
Y: Okay. Tell me more.
S: I've been doing the API side of the mobile app for six months now. The tokens, the deep links, the push notifications. And I've realised that's the part of the work I enjoy most. I like seeing what I build in people's hands. With billing, I'm good at it, but honestly it's not what I want to be doing for the next year.
Y: That makes sense. And Lena's team could use someone who knows the API as well as you do.
S: That's what I thought. Lena and I talked about it informally, she'd be happy to have me. I haven't said anything official, I wanted to talk to you first.
Y: I appreciate that. So, my honest reaction. I think it's a good move for you, and probably a good move for us too, in the long run. The problem is timing. Q1 is Team plan billing. It's one of our three goals for the quarter, and you're the person who knows the billing code. If you move in January, I don't know who does the migration.
S: I know. That's the part I've been struggling with.
Y: What would you suggest?
S: I've thought about it. The billing work is mostly January and February: the new seat counting, the invoices, the migration. If I do that, and the go-live at the end of February, I could move to mobile from March. And I'd document everything as I go, so whoever comes next isn't starting from zero.
Y: That's a reasonable plan. Who would own billing after you?
S: That's the open question. Maybe the new backend hire, if we hire someone in Q1. Or Ade from the web team. He's been asking to learn more about the payments side.
Y: Ade could be good. Let me think about it. I don't want to decide this today, because it depends on how the billing build goes in January and whether we get the hiring done. Can we agree to revisit it in January, once we see how the first weeks of billing go?
S: Yes, that's fair. As long as it's on the table.
Y: It's on the table. I'll put a reminder in for the two of us in the second week of January. And in the meantime I'll talk to Lena, so she knows it's a real conversation and not just a chat in the kitchen.
S: Thanks. Can I tell Lena we've talked about it?
Y: Yes, of course.
S: Great.
Y: Is there anything I can do between now and then to make the billing work easier? I'd rather you get to March without burning out.
S: Honestly, protect my time. In the last few weeks I've been pulled into a lot of support questions about invoices, because I'm the one who knows. If those could go to someone else first, Anna's team or a doc, that would help a lot.
Y: That's fair. I'll ask Anna whether her team can take the first pass on invoice questions. And could you write a short page on the most common ones? Then they have something to answer from.
S: I can do that. There are maybe five questions that come up again and again.
Y: Perfect. Anything else on your side?
S: One small thing. The developer conference in Lisbon in February. I submitted a talk about how we built the push notifications. If it gets accepted, can I go?
Y: If it's accepted, yes. Send me the dates, and we'll make sure it doesn't land on the billing go-live.
S: It's mid-February. I'll check the exact days.
Y: Okay. And how are things otherwise? With the team, the way we plan, anything.
S: Mostly good. The planning is better than it was in the summer. The one thing I'd change is that we decide things in meetings and then nobody writes them down, and two weeks later people remember them differently.
Y: That's fair, and it's partly on me. We've started recording the bigger meetings, so there are notes now. If something important is decided in a smaller meeting, ping me and I'll make sure it ends up in the doc.
S: Will do.
Y: Okay. So, to sum up. You'd like to move to the mobile team in Q1, ideally from March, after the billing go-live. We revisit it in January. I talk to Lena, and to Anna about the invoice questions. You write the page on the common invoice questions and send me the conference dates.
S: Sounds good. Thanks for being so open about it.
Y: Thanks for telling me early. Good luck with the overnight tests.
S: Ha, thanks. See you tomorrow.
"""

M5_NOTES = """
## Summary
A one-to-one between You and Sam Lee. Sam's login fix was merged, with overnight tests running until Saturday, and he will join the beta testers' call next Thursday. Sam asked to move to the mobile team in Q1, because the mobile API work is what he enjoys most. You support it in principle, but Sam is the one who knows the billing code and Team plan billing is a Q1 goal; Sam suggested finishing the billing go-live at the end of February and moving from March. They agreed to revisit it in January, once the first weeks of the billing work show how it is going.

## Key decisions
- Sam's move to the mobile team is revisited in January; nothing is decided now.
- If his talk is accepted, Sam goes to the developer conference in Lisbon in February, away from the billing go-live.

## Action items
- [ ] Set a reminder to revisit Sam's move, in the second week of January (Owner: You)
- [ ] Talk to Lena about Sam's wish to join the mobile team (Owner: You)
- [ ] Ask Anna whether her team can take the first pass on invoice questions (Owner: You)
- [ ] Write a short page on the most common invoice questions (Owner: Sam Lee)
- [ ] Send the dates of the Lisbon conference (Owner: Sam Lee)

## Open questions
- Who owns billing after Sam moves: a new backend hire, or Ade from the web team.

## Discussion
### The move to mobile
- Sam has done the mobile app's API side for six months (tokens, deep links, push notifications) and wants to keep building what people hold in their hands.
- Lena has said informally that she would be happy to have him.
### Protecting Sam's time
- Invoice questions from support take a lot of Sam's time; Anna's team could answer first, from a short page Sam writes.
### How the team works
- Decisions made in meetings are not always written down; the bigger meetings are now recorded, and Sam will flag decisions from smaller ones.
"""

M5_MY_NOTES = "Sam -> mobile team in Q1 (from March?). Revisit in Jan. Talk to Lena. Ask Anna re invoice questions."


# ── 6. Réunion fournisseur (in French) ──────────────────────────────────────────
M6_TRANSCRIPT = """
C: Bonjour, vous m'entendez bien ?
Y: Bonjour Claire, oui, très bien. Merci d'avoir pris le temps.
C: Avec plaisir. Je préférais vous appeler plutôt que d'envoyer un mail, parce que j'ai une mauvaise nouvelle pour votre commande de Lyon.
Y: Ah. Je vous écoute.
C: Alors, pour rappel, la commande, c'est vingt-quatre ordinateurs portables, vingt-quatre stations d'accueil et vingt-quatre écrans de vingt-sept pouces, avec une livraison prévue le 1er décembre dans vos nouveaux bureaux, rue Garibaldi.
Y: C'est ça.
C: Les écrans sont chez nous, aucun problème. Les ordinateurs aussi, en grande partie. Le souci, ce sont les stations d'accueil, et une partie des claviers. Le fabricant a du retard sur ce modèle de station, et il nous a confirmé hier une arrivée chez nous le 4 décembre. Du coup, nous ne pourrons pas vous livrer le 1er. La livraison glisse au 8 décembre.
Y: Le 8 décembre… D'accord. Ça fait une semaine de retard.
C: Oui, je suis vraiment désolée. On a cherché un modèle équivalent chez un autre fabricant, mais il n'est pas entièrement compatible avec les ordinateurs que vous avez choisis : la charge fonctionne, mais pas les deux écrans.
Y: Et pour les claviers, c'est quoi exactement ?
C: Sur les vingt-quatre portables, six sont arrivés avec un clavier QWERTY au lieu d'AZERTY. Une erreur de l'entrepôt du fabricant. Les bons arrivent avec les stations, donc le 4 chez nous aussi.
Y: D'accord. Le problème pour nous, c'est que trois personnes commencent le 2 décembre à Lyon. Elles ne peuvent pas attendre une semaine sans ordinateur.
C: Oui, vous me l'aviez dit. J'ai pensé à deux solutions.
Y: Allez-y.
C: La première : une livraison partielle le 1er, avec les écrans et les dix-huit portables qui sont prêts, puis le reste le 8. La deuxième : on livre tout ensemble le 8, et en attendant on vous prête trois portables de notre parc de prêt, configurés comme les vôtres, à partir du 1er.
Y: Hmm. Et la livraison partielle, ça veut dire deux passages du technicien pour l'installation ?
C: Oui, deux passages. Et honnêtement, installer les postes sans les stations, ça veut dire que vos équipes branchent tout une première fois, puis une deuxième fois quand les stations arrivent.
Y: Alors je préfère la deuxième solution. Une seule livraison le 8, une seule installation, et les trois portables de prêt pour les nouveaux arrivants.
C: C'est ce que j'aurais conseillé aussi. Les portables de prêt, je peux les faire livrer le 1er au matin.
Y: Parfait. Ils auront nos logiciels ?
C: On installe le système et la configuration de base, comme pour les vôtres. Pour vos applications, il faudra que votre équipe informatique fasse la suite, comme d'habitude.
Y: D'accord, je préviendrai notre équipe IT.
C: Ensuite, pour l'installation, notre technicien peut venir le 8 après-midi, ou le 9 au matin.
Y: Le 9 au matin, c'est mieux. Le 8, le bureau sera plein de cartons, on reçoit aussi les meubles cette semaine-là.
C: Très bien, je note : livraison le 8 décembre, installation le 9 au matin, à partir de neuf heures.
Y: Et est-ce que ce retard change quelque chose sur la facture ?
C: Sur les prix, non, rien ne change. Et pour compenser le retard, nous vous offrons les frais de livraison et le prêt des trois portables. Je vous envoie le devis mis à jour.
Y: C'est apprécié, merci. La facture part quand ?
C: À la livraison, donc le 8, avec un paiement à trente jours comme prévu.
Y: Très bien. Il y a un risque que le 8 glisse aussi ?
C: Je ne peux pas vous le garantir à cent pour cent, mais le fabricant nous a donné une date ferme pour le 4, et nous avons deux jours de marge. Si quoi que ce soit change, je vous appelle le jour même, pas la veille.
Y: D'accord. Et si ça glisse encore, on pourrait garder les portables de prêt plus longtemps ?
C: Oui, sans problème, aussi longtemps qu'il le faudra.
Y: Bien. Une question sur les écrans : c'est bien le modèle avec le pied réglable en hauteur ?
C: Oui, réglable en hauteur et pivotant. Celui que vous avez essayé dans notre showroom.
Y: Parfait. Et les câbles ? La dernière fois, à Paris, il manquait la moitié des câbles USB-C.
C: Je m'en souviens. Cette fois, chaque station arrive avec son câble, et j'ai demandé au technicien de tout vérifier avant de partir. Vous signerez le bon d'installation seulement quand tout fonctionne.
Y: Très bien, merci.
C: Il y a autre chose : les huit anciens portables que vous vouliez nous faire reprendre. On peut les récupérer le 9, en même temps que l'installation. L'effacement des données est certifié, et vous recevez le certificat sous une semaine.
Y: Ça tombe bien. Ils seront prêts, je les mets de côté.
C: Il faudra simplement retirer les comptes et le chiffrement avant, sinon on ne peut pas les effacer proprement.
Y: D'accord, je le note pour l'équipe IT.
C: Et dernière chose, pour la garantie : comme la livraison est décalée, la garantie de trois ans démarre le 8 et non le 1er. Vous ne perdez rien.
Y: Parfait. Je récapitule : la livraison passe du 1er au 8 décembre, à cause des stations d'accueil et des claviers. Trois portables de prêt arrivent le 1er au matin pour les nouveaux arrivants. L'installation, c'est le 9 au matin. Les frais de livraison sont offerts. Vous reprenez les anciens portables le 9. Et vous m'envoyez le devis mis à jour et un bon de livraison corrigé.
C: C'est tout à fait ça. Je vous envoie tout cela cet après-midi.
Y: Merci Claire, et merci d'avoir appelé tôt.
C: Merci à vous, bonne journée.
"""

M6_NOTES = """
## Summary
Claire Martin, du fournisseur de matériel, a appelé pour prévenir d'un retard sur la commande du nouveau bureau de Lyon (24 ordinateurs portables, 24 stations d'accueil, 24 écrans de 27 pouces). Le fabricant livre les stations d'accueil en retard, et six portables sont arrivés avec un clavier QWERTY au lieu d'AZERTY : la livraison glisse du 1er au 8 décembre. Plutôt qu'une livraison partielle, une seule livraison le 8 a été retenue, avec trois portables de prêt dès le 1er pour les personnes qui commencent le 2 décembre. Les prix ne changent pas, et le fournisseur offre les frais de livraison et le prêt.

## Key decisions
- La livraison passe du 1er au 8 décembre, en une seule fois (pas de livraison partielle).
- Trois portables de prêt sont livrés le 1er décembre au matin pour les nouveaux arrivants, et gardés aussi longtemps que nécessaire.
- L'installation par le technicien a lieu le 9 décembre au matin, à partir de 9 h.
- Les frais de livraison sont offerts ; les prix ne changent pas ; facture à la livraison, paiement à 30 jours.
- La garantie de trois ans démarre le 8 décembre.

## Action items
- [ ] Envoyer le devis mis à jour et le bon de livraison corrigé (Owner: Claire Martin, Due: cet après-midi)
- [ ] Livrer les trois portables de prêt (Owner: Claire Martin, Due: 1er décembre)
- [ ] Prévenir l'équipe IT : installer les applications sur les portables de prêt, et retirer les comptes et le chiffrement des huit anciens portables (Owner: You)
- [ ] Reprendre les huit anciens portables et envoyer le certificat d'effacement (Owner: Claire Martin, Due: 9 décembre)

## Open questions
- Le 8 décembre dépend de l'arrivée des stations chez le fournisseur le 4 ; Claire appellera le jour même si cela change.

## Discussion
### Cause du retard
- Le fabricant livre les stations d'accueil le 4 décembre ; un modèle équivalent d'un autre fabricant ne gère pas les deux écrans.
- Six portables ont un clavier QWERTY ; les claviers AZERTY arrivent avec les stations.
### Livraison partielle ou complète
- Une livraison partielle le 1er aurait demandé deux passages du technicien et un double branchement des postes.
- Une seule livraison le 8, avec des portables de prêt, a été préférée.
### Installation et reprise
- Chaque station arrive avec son câble ; le bon d'installation n'est signé que quand tout fonctionne.
- Les huit anciens portables sont repris le 9 avec un effacement certifié.
"""

M6_MY_NOTES = "Demander devis + bon de livraison à jour. Prévenir IT : 3 portables de prêt le 1er, anciens portables prêts pour le 9."


# ── 4. Q1 roadmap planning (the long one: over 60,000 characters, so get_transcript pages) ──
# The meeting walks through lists (the launch checklist, the billing requirements). Each item's discussion is written
# out; only the way an item is brought up and acknowledged is picked from a few phrasings (a fixed seed, so the output
# never changes between runs). The fact the test checks, "offline mode research gets two weeks in March", is said only
# at the very end: the notes don't have it, and nothing before it says it.

M4_OPENING = """
Y: Okay, I think that's everyone. Marc, I think you're on mute.
M: Sorry, yes. I'm here now.
Y: Great. So, we have an hour and a half, which sounds like a lot but isn't, for a whole quarter. Gusan is running, so we'll have notes and nobody needs to type everything.
P: Thank goodness.
Y: The agenda is in the doc. First, a quick look back at how Q4 is going, ten minutes at most. Then the leftovers from Q4. Then the three goals we came out of the offsite with: the mobile launch, Team plan billing, and offline mode research. For each one I want to agree what done means, who owns it and what's still open. Then targets, capacity week by week, risks, a few other things, and we wrap up.
S: Can we try to actually finish capacity this time? Last quarter we ran out of time and I spent October guessing.
Y: That's the plan. If we run late, we cut the other things, not capacity.
A: I have one thing for other business, about the support rota over the holidays.
M: And I have two small ones.
Y: Noted, both. Priya, do you want to start with Q4?
"""

M4_Q4 = """
P: Sure. So, Q4 so far, which means October and the first part of November. Active teams went from twelve hundred and forty at the start of the quarter to fourteen hundred and ten last week. That's the best quarter we've had. Monthly churn is at 2.1 percent, down from 2.6. The calendar sync release in October is most of that, I think. The teams that turned it on leave at about half the rate of the others.
M: And sign-ups are up thirty percent on Q3, but that's partly the back-to-school season. I wouldn't read too much into it yet.
P: Fair. The reporting tab is used by thirty-eight percent of Team accounts, which is lower than we hoped. Most of that is the hours report. The cost report is barely touched.
Y: Do we know why?
P: From the interviews, people don't trust the cost numbers, because the hourly rates in Bluefin are often out of date. So it's a data problem more than a feature problem.
A: That's consistent with support. Every second question about the cost report is "why does it say this person costs nine euros an hour".
A: And while I'm on support: tickets per hundred teams went down from nine to seven a month this quarter, and we answer ninety percent of tickets within two hours. The one kind that went up is invoices.
P: The NPS from the October survey is forty-one, up from thirty-four in the spring.
M: The comments are mostly about swaps and calendar sync. The detractors mostly mention the price, and the mobile app not being out yet.
Y: Well, one of those we're fixing. Anything that went badly?
S: The two outages in October. Forty minutes and twenty minutes, both from the database failover. We fixed the configuration and there's been nothing since, but it was a bad week.
A: And the school that left. That one hurt.
Y: Westbrook?
A: Westbrook. Four hundred seats. They moved to their district's system, which nobody could have changed. Still, it's the biggest single loss we've had.
Y: Right. Okay, I think that's the picture. A good quarter with a couple of bruises.
Y: One more thing before the leftovers, about how we plan. Last quarter we set five goals, finished two, and the other three dragged on. I think we had too many, and nobody said no to new things in the middle of the quarter.
P: And we never wrote down what "done" meant, so each goal had three different finish lines.
S: And capacity, as I said.
Y: So this time: three goals, a written "done" for each, capacity week by week, and anything new that comes up during the quarter goes on a list for Q2, unless it's a real emergency. If something has to come in, something else goes out, and we say which.
A: Who decides what's an emergency?
Y: Priya and I, together, and we tell everyone the same day.
M: Can we also look at the goals together every month, not only at the end? Last time we found out in September that the reporting work hadn't even started.
Y: Yes. Thirty minutes, on the first Monday of each month.
"""

M4_LEFTOVERS_INTRO = """
P: Before Q1 itself, the leftovers from Q4. There are ten things we didn't finish. For each one I'd like a quick call: keep it, drop it, or fold it into one of the three goals.
Y: Go.
"""

M4_LEFTOVERS = [
    ("the hourly rates import", """
P: So the cost report has the right numbers, people can load their staff's rates from a spreadsheet. It's half done.
Y: Keep it. It's what makes the cost report trustworthy, and we just heard that's the whole problem. But after the launch.
P: February, then.
"""),
    ("the new notification settings page", """
P: Iris redesigned it, it's built, and it's waiting for testing. It's small.
A: Please ship it. Half the "too many emails" tickets would go away.
Y: Ship it in December, before the launch.
"""),
    ("the Slack integration", """
M: Posting rota changes to a Slack channel. About twenty customers have asked for it.
S: It's half a week of work, but then it's another thing to look after.
Y: Drop it for Q1. We have enough on.
M: Fine, but I'd like to bring it back for Q2.
"""),
    ("public holidays on the rota", """
P: It's done for the UK and France, not for Germany and Spain.
S: The data is there for those too, it's a day of work.
Y: Then finish it in December.
"""),
    ("the formatted Excel export", """
A: People want the rota as a proper Excel file, with colours, not a CSV.
S: That's a separate library and about a week. The CSV is there and works.
Y: Drop it. If someone really needs colours, they can open the CSV and add them.
"""),
    ("two-step sign-in for admins", """
S: It's built for the web, but not required. We wanted the apps to support it before we make it required for admins.
P: The apps support it already. It's in the beta.
Y: Then we make it required for admins in February, after the launch, with a month's warning.
"""),
    ("turning off the old reports page", """
P: Four percent of report views still go to the old page. We said we'd turn it off in Q4.
A: Can we email the teams that still use it first? It's about thirty teams.
Y: Yes. Email them in December and turn it off in January.
"""),
    ("an API for payroll partners", """
M: Two payroll companies asked for an API to pull hours out of Bluefin for their customers.
S: That's a big one. Authentication for partners, documentation, support. It's a quarter of work on its own.
A: I hear about payroll exports all the time, though. Most people would be happy with a better CSV.
Y: Then drop the partner API for Q1, and let's look at the export when we plan Q2. It's close to the top of the list.
"""),
    ("the setup checklist for new teams", """
A: The checklist that shows new admins what to set up first. It's built, and it works, we just never turned it on for everyone.
Y: Why not?
A: We wanted to test it with a few teams first, and then nobody had time to look at the results. They were good, by the way.
Y: Then turn it on in December.
"""),
    ("the database upgrade", """
S: The Postgres upgrade. It was planned for October and we postponed it after the outages.
Y: When do you want to do it?
S: A Sunday morning in January, after the launch has settled. It needs about an hour of downtime, and I'd like Lena around in case the apps behave strangely.
Y: Keep it, a Sunday in January.
"""),
]

M4_MOBILE = """
Y: Okay. Goal one, the mobile launch. Priya, where are we?
P: The beta has been running for three weeks. Sixty-one testers today, mostly from twelve customer teams. The app does the rota, shift swaps, availability and push notifications. We said at the offsite that we launch on iOS and Android on the same day, 7 January.
P: Some numbers from the beta, so we know what normal looks like. About seventy percent of testers open the app on a working day, three times a day on average, mostly in the morning and just before a shift. Two hundred and ten swaps have been made in the app so far, more than on the web for the same teams. And seventy-eight percent of the notifications about rota changes are opened within an hour.
Y: That last one is the number I'll show the board.
M: It's also the number I'll put in the launch email, if it holds.
M: Is 7 January still realistic?
P: It's tight but possible. The critical path is the App Store. Apple slows down over the holidays, so we want to submit in the first half of December. That means a release candidate by the tenth.
S: On the API side I'm fine for the tenth, as long as nothing big comes out of the beta.
Y: What counts as done for the launch? I want us to be strict about this.
P: My proposal: done means both apps are live in the stores, every Team and Starter customer can sign in with their existing account, the rota, swaps, availability and notifications work, the crash-free rate is above 99.5 percent in the last week of the beta, and support has the help articles.
A: And support is trained. Not only the articles.
P: And support is trained, yes.
Y: I'd add one thing: we know how many people use it. The analytics events need to be there from day one, or we'll be guessing in February.
P: Agreed, I'll add it.
M: What's explicitly not in the launch? I need to know what not to promise.
P: Clock-in, the cost report, editing the rota as a manager beyond approving swaps, tablets, and anything offline. The app shows the last rota it loaded when there's no signal, read-only, but that's not offline mode.
M: Good. Write that down for me as one list, please. If it's not on the list, I won't mention it.
P: Will do.
Y: Who owns the launch overall?
P: I do, with Lena for the app itself. Sam for the API, Marc for the launch communication, and Anna for support.
Y: Okay. Let's go through the launch checklist, quickly. I'd like a status on every item, so we know where the real risks are.
P: Sure. There are twenty-seven items. I'll read them out and the owners say where they are. When Lena or Kofi own something, I'll read their update, they sent it this morning.
"""

M4_CHECKLIST = [
    ("BF-1182", "push notifications for rota changes", """
P: Lena's update: iOS is done and in the beta. On Android the notification channels aren't set up yet, so every notification arrives with the same importance, and a swap request makes the same noise as a reminder. She expects to fix it by the end of November.
S: On the server side it's done. One thing: the Android tokens change more often than we thought, so we now send a fresh one every time the app opens.
"""),
    ("BF-1190", "the token refresh endpoint for the apps", """
S: Built and in the beta. Refresh tokens last thirty days, and they rotate each time they're used. What's left is the rate limit. I set it quite low, and a few testers hit it when they had bad signal and the app kept retrying. I'll raise it and add a back-off in the app.
Y: Has anyone outside looked at it from a security point of view?
S: Not yet. The penetration test in December covers it, it's on their list.
"""),
    ("BF-1204", "store screenshots and listing text", """
M: The drafts are in Figma. Six screenshots for each store, in the two iPhone sizes and for Android. The text is drafted in English. French and German come after launch, as we said.
P: Can we use rotas that look real, not "John Smith, Shift 1"? The screenshots are what people judge us on.
M: Yes, Iris is making up a school with believable names. It's called Hillcrest Primary for now.
"""),
    ("BF-1207", "privacy labels for both stores", """
P: That's mine. Apple's privacy label and Google's data safety form. I have the list of what the app collects: account details, the rota data, crash reports and the analytics events. The answers have to match our privacy policy exactly, so I'll check them with legal next week.
A: Do we say anything about location? People will ask, because of clock-in.
P: There's no location in the first version, so the label says we don't collect it. That's one more reason to leave clock-in out.
"""),
    ("BF-1211", "crash reporting and the crash rate", """
P: Kofi's numbers: crash-free sessions are at 99.1 percent on iOS and 98.4 on Android. The target for the launch is 99.5 on both. The top Android crash is the date picker on some Samsung phones running Android 12. That's about half of all Android crashes on its own.
S: Is that ours or the library's?
P: The library's, but there's a newer version with a fix. Lena's team is testing the upgrade this week.
"""),
    ("BF-1215", "the accessibility pass", """
P: Iris did the pass last week with Kofi. Forty issues found, twenty-six fixed. The big ones left are the rota grid with VoiceOver, where you can't tell which day a shift is on, and text that gets cut off at the largest text size.
Y: I want the VoiceOver one fixed before launch. Two of our school customers have staff who rely on it.
P: Okay, I'll make it a must-fix.
"""),
    ("BF-1220", "links from emails straight into the app", """
S: Done on iOS. When you tap a shift link in an email, it opens the shift in the app if it's installed, and the web page if not. On Android the link check fails on our domain, I think because of a redirect on the website. I need Marc's help with the website settings.
M: Send me what you need, I'll do it this week.
"""),
    ("BF-1223", "clock-in with location", """
P: This one is a decision rather than a status. It's half built, but it needs the location permission, the privacy labels change, and the managers' side isn't designed at all. I'd like to take it out of the launch officially and plan it for the spring.
A: Customers will ask for it, but I'd rather say "spring" than launch something half working.
Y: Agreed. Clock-in is out of the first release. Marc, that goes on your list of what's not in the launch.
M: Got it.
"""),
    ("BF-1231", "help from inside the app", """
A: We're using the same help widget as the web app, inside the app. It works, it's a bit slow to open. The canned answers for mobile questions are written. What I still need to decide is the support hours we show in the app, because the web says nine to six and some schools start at seven.
Y: Start with nine to six, and let's look at when the tickets actually come in after the launch.
"""),
    ("BF-1236", "the tablet layout", """
P: Not for launch. On an iPad it runs the phone layout, which works but isn't pretty. Lena thinks a proper tablet layout is about three weeks of work. I'd like to wait and see how many tablet users we actually get.
M: Schools love iPads, just so you know.
P: I know. That's why we'll measure it from day one.
"""),
    ("BF-1240", "dark mode", """
P: Iris says it's done, except the shift colours. Some of the colours customers pick for their shifts are unreadable on a dark background. She's working on a way to adjust them automatically.
S: Do we need to change what the API sends?
P: No, it's all in the app.
"""),
    ("BF-1244", "analytics events", """
P: Thirty-one events defined, twenty-two in the app. The names match the web app, so the dashboards work for both. The remaining nine are the swap flow and the settings screens. Lena says next week.
Y: Including when someone opens a notification? I want to know whether the notifications actually bring people back.
P: Yes, that's one of the nine.
"""),
    ("BF-1249", "the first run for invited staff", """
P: When a staff member gets the invite email and installs the app, they see three screens and then their next shift. Iris redesigned the second screen after the beta feedback, because people didn't understand what "availability" meant there.
A: What happens if they don't have an account yet? That's half our tickets on the web.
P: The invite link creates it. They only choose a password, or sign in with Google or Apple.
"""),
    ("BF-1252", "editing availability", """
P: Done. Staff can set the days and hours they can work, and repeat them every week. The one open bug is that a change made on the web doesn't show in the app until you pull to refresh.
S: That's mine, the app isn't told when availability changes. I'll add it to the same push we use for shift changes.
"""),
    ("BF-1258", "shift swaps", """
P: Done, and the most loved feature in the beta. One edge case: if two people offer to take the same shift at the same moment, both see "accepted" for a few seconds, and then one of them gets an error.
S: I can fix that on the server. The second person should get a clear message, something like "someone else took this shift".
Y: Please. That kind of thing makes people distrust the whole app.
"""),
    ("BF-1263", "showing the last rota when there's no signal", """
P: The app keeps the next fourteen days of your rota on the phone, read-only, and shows a banner when you're offline. That's done. And I want to be very clear for Marc: this is not offline mode. You can't swap, you can't change anything.
M: Understood. I'll say "see your rota even without signal", and nothing more.
P: That's exactly right.
"""),
    ("BF-1266", "the build and release pipeline", """
S: Builds for both stores are signed on the build server now, nobody builds on their laptop anymore. The Android signing key is in the vault. Uploading to the Play Console is automatic. For Apple it's still a manual upload, which is fine for now.
Y: Who besides you can do a release?
S: Lena. I'll walk Kofi through it too, so there are three of us.
"""),
    ("BF-1270", "the beta feedback", """
P: A hundred and twelve pieces of feedback so far. Eighteen are bugs that are still open, and seven of those are must-fix for the launch. The rest are ideas, and a lot of them are the same idea: people want to see their colleagues' shifts, not only their own.
A: The managers want that too. Who's working when I'm working.
P: It's already a setting on the web. We just don't show it in the app yet. I'd like to add it after the launch.
"""),
    ("BF-1274", "help centre articles for the app", """
A: Nine articles planned, three written. The rest wait until the screens are final, otherwise we redo all the screenshots. Once we have the release candidate, my team needs a week.
Y: So with the candidate on the tenth, the articles are ready around the seventeenth.
A: Yes, before the holidays.
"""),
    ("BF-1279", "the launch email and the blog post", """
M: First drafts in early December. The email goes to all account owners and admins on launch day, and a shorter one to staff who've signed in to the web app in the last month. The blog post is a short one, with a video of a shift swap.
Y: Keep the video short. Thirty seconds.
M: Thirty seconds and no music, I promise.
"""),
    ("BF-1283", "support staffing in launch week", """
A: I'd like two extra people on the queue in launch week. We can borrow one from onboarding. The other I'd like to hire as a temp for January, because the first week of January is also when the schools come back and ask about everything else.
Y: How much would that be?
A: About four thousand for the month. I'll send you the numbers.
Y: Send them, I think it's fine.
"""),
    ("BF-1288", "the load on the API from the apps", """
S: Right now the app asks the server for changes every sixty seconds while it's open. With the beta testers that's nothing. With all our staff users it would roughly triple our API traffic. I want to switch to refreshing when a push arrives, plus once when the app opens. Then we're at maybe plus forty percent.
Y: Is that before the launch?
S: It has to be. I'll load test it in the first week of December.
"""),
    ("BF-1291", "when we submit to the stores", """
P: As I said, we submit to both stores by the fifteenth of December at the latest. Apple's holiday break usually starts around the twenty-second. If they reject us, we want at least a week to fix it and submit again.
S: Google is usually faster, a day or so.
P: Yes, but we launch both together, so Apple sets the pace.
"""),
    ("BF-1296", "the oldest phones we support", """
P: Lena suggests iOS 16 and up, and Android 9 and up. From the web analytics, that covers about ninety-four percent of the phones our users have. Supporting older versions would cost a lot of testing for very few people.
A: What do we tell the other six percent?
P: That they can keep using the web app on their phone, which works fine.
"""),
    ("BF-1300", "the app's name and icon in the stores", """
M: The name in the stores is "Bluefin Rota", because "Bluefin" on its own is taken on the App Store by a fishing game. The icon is the same as the web app's, on a dark blue background. Both are approved by everyone who needs to approve them, which is me and Iris.
Y: Bluefin Rota is fine. People search for "rota" anyway.
"""),
    ("BF-1304", "asking people for a rating", """
P: We'll ask, but only after something good has happened, like a swap that got approved, and never in their first week. At most three times a year, which is Apple's limit anyway.
M: The rating matters a lot at the start. At four and a half or more, the stores show us far more often.
"""),
    ("BF-1307", "languages in the app", """
P: English, French, German and Spanish, like the web app. The translations come from the same files, so anything that's translated on the web is translated in the app. Eleven new strings are still missing in German.
M: I'll send them to the translator together with the store text.
"""),
]

M4_MOBILE_END = """
Y: Thanks. So for the launch the real risks are the Android crash rate, the VoiceOver fix, the change to how the apps refresh, and the submission date. Everything else is on track or a choice we've just made.
P: That's how I see it too.
"""

M4_LAUNCH_COMMS = """
Y: Marc, before we leave the launch, can you walk us through the launch communication? I'd like everyone to know what goes out when.
M: Sure. There are five pieces. First, a banner in the web app from launch day, for everyone who signs in: the app is here, with the store links. It stays up for a month, and people can close it.
M: Second, the email to account owners and admins on launch day, which I mentioned. Third, the shorter email to staff, the same day but in the afternoon, so the managers hear about it first. I don't want a manager to find out from their own staff.
A: Thank you. That happened with calendar sync and I had three angry calls.
M: I remember. Fourth, the blog post and the video, also on launch day. And fifth, the school bulletins. A lot of our school customers have a staff bulletin, and I'd like to give them a ready-made paragraph, and a poster for the staff room with a QR code.
Y: A poster. I like that.
M: It costs almost nothing, and schools love printed things. Iris would need half a day for it.
P: Another half day of Iris.
M: I know, I know. I can start from the back-to-school poster, so it's mostly swapping the picture.
Y: What about the press?
M: I'd keep it small. A note to the two education newsletters that wrote about us last year, and the small business newsletter that covered calendar sync. No agency, no press release. The app isn't news for journalists, it's news for our customers.
Y: Agreed. And the budget?
M: About two thousand for a small campaign in the app stores, mostly so that competitors can't bid on our name. That's it.
S: People bid on our name?
M: Rotaworks does, on Google. It's normal. Annoying, but normal.
Y: Fine, two thousand. And after the launch?
M: A follow-up email ten days after, to the managers whose staff haven't installed it yet, with a short how-to for getting the team on board.
A: That one will be useful. The managers who need it most are the ones who don't read the first email.
"""

M4_SUPPORT_READY = """
Y: Anna, support readiness. What does your team need?
A: Four things: training, the known issues, an escalation path, and answers for the schools. Training first: two sessions of an hour with Priya and Lena in December, on the release candidate, so my team has actually used the app before the customers have. I don't want them learning it from tickets.
P: We can do the sixteenth and the seventeenth of December, once the candidate is out.
A: Good. Second, the known issues. I want a short list, updated every day in launch week, of what we know is broken and what to tell people. Priya, can that come out of your triage?
P: Yes, I'll keep it in the launch channel, one line per issue.
A: Third, escalation. If something is badly wrong, say people can't sign in, who do we call at seven in the morning? Last time it took an hour to find someone.
S: In launch week it's me, then Lena. I'll put our numbers in the support handbook.
A: And fourth, the schools. They'll ask about data on staff phones, whether staff have to use their own phones, and whether the app works on school iPads. I'd like written answers that Priya and legal agree with, so my team doesn't improvise.
Y: Especially the personal phones question. Some of the unions have opinions about that.
A: Exactly. The honest answer is: nobody has to install the app, the web app works on any phone, and the app only sees Bluefin data.
P: I'll draft those answers together with the privacy labels. It's the same work.
"""

M4_BETA_REQUESTS = """
P: One more thing on the launch: the top requests from the beta, so we're honest about what we're not doing. There are eight.
P: The first one, seeing colleagues' shifts, we've covered. That's the first update after the launch.
P: Second: a widget on the phone's home screen with your next shift. Lena loves this one. It's about a week for each platform.
Y: Q2. It's lovely, but nobody leaves us for lack of a widget.
P: Third: adding a shift to the phone's own calendar. Calendar sync already does this for everything, but people want a button for a single shift.
S: That's small. The data's already there.
P: Then the first update. Fourth: clock-in, which we've moved to the spring.
P: Fifth: swapping part of a shift. "I can only cover the first half." That's complicated for managers, because the rota has to split a shift in two.
A: The cafés and restaurants ask for that a lot. Lunch shifts get split all the time.
Y: Not planned. Let's note it and see if it keeps coming up.
P: Sixth: messages between staff. People want to chat in the app.
Y: We're not building a chat app. They have one already.
M: Several, probably.
P: Seventh: seeing how many hours you've worked this month. It comes from the hours report, so it's small. The first update, if there's room.
P: And eighth: dark mode on the web too, not only in the app. That's Iris, and it gets much cheaper once the design system is shared. So, later.
Y: Good. That's a sensible list.
"""

M4_BILLING = """
Y: Okay, goal two, Team plan billing. Sam, do you want to set it up?
S: Sure. So, today the billing for Team is, to be honest, a bit of a mess under the hood. The number of seats is set by hand. When a customer adds staff, the seat count doesn't change until someone changes it, either the customer on the billing page or Anna's team. Half our customers pay for fewer seats than they use, and some pay for more. Invoices come straight out of Stripe and don't have the things schools need, like purchase order numbers. And only the account owner can see the invoices.
A: Invoices are the biggest topic in support after logins. About a fifth of all tickets.
Y: What's the goal for Q1, in one sentence?
S: Customers pay for the seats they actually use, automatically and correctly, and they get invoices they can hand to their finance people without writing to us.
Y: I like that. And what does done mean?
S: Seats are counted automatically, with proration. Invoices have PO numbers, tax IDs and the right company details. Admins can see and download invoices. Schools can pay by bank transfer. And every existing Team customer has been moved to the new setup, without anyone being charged wrongly.
M: And the price change we're discussing next week fits into all this?
S: Yes. Whatever the price is, the new setup has to be able to change it on a date, and leave customers who paid for the year on their old price until they renew. That's not hard, but it has to be designed in from the start.
Y: When does it go live?
S: My proposal is the end of February. January for building, the first half of February for testing and a dry run of the migration, then the go-live in the last week of February. It's also the winter holidays for a lot of schools then, so the school accounts are quieter.
A: The end of February is good for support. The worst time would be the first half of January.
Y: Okay. Who's on it besides you?
S: Ade from the web team for the billing pages, two days a week. And Anna's team for testing with real customers.
Y: Let's go through the requirements. Same as before, one by one.
S: There are sixteen. I'll go through them.
"""

M4_BILLING_ITEMS = [
    ("counting seats automatically", """
S: A seat is a member who was active in the billing period: they signed in, or they had at least one shift on the rota. People who were invited and never showed up don't count. The count is taken at the end of each period.
A: What about managers who never have shifts but sign in every day?
S: They sign in, so they count. That's the "signed in" part.
Y: I'm happy with that. It's easy to explain: if you used it, it counts.
"""),
    ("adding seats in the middle of a month", """
S: Today, if a customer adds seats mid-month, we charge the full month for them. With proration they only pay for the days that are left. Stripe does the maths. Customers have been asking for this for a long time.
M: It's also a sales argument, by the way. You only pay for the days you use.
S: As long as we don't promise the same for seats that are removed. That's the next one.
"""),
    ("removing seats", """
S: When the number of seats goes down, the change takes effect at the next renewal, not immediately. That's how almost everyone does it, and it avoids a refund every time someone leaves.
A: I'd like the billing page to say that clearly. "You'll pay for twelve seats from the first of March." Otherwise people think we're cheating them.
S: Noted, Ade can do that.
"""),
    ("purchase order numbers on invoices", """
S: A field on the billing page where the customer enters a PO number, and it appears on every invoice until they change it. Schools need this. Without it, their finance office sends the invoice back.
A: Some schools want a different PO number on each invoice.
S: Then they change it before the invoice is made. We'll email the billing contact five days before, as a reminder.
"""),
    ("several billing contacts", """
S: Invoices go to up to three email addresses, not only the owner's. So the head teacher and the school office both get them.
Y: Is three enough?
A: For almost everyone. The one district that wants more has its own contract anyway.
"""),
    ("invoices for admins, not only the owner", """
S: Today only the owner sees invoices. We'll add a billing admin role. Someone with it sees the invoices and the payment method, without being able to change the rota or delete the account.
P: Is that a new role, or a permission on the existing admin role?
S: A new role. Mixing billing into the admin role confused people in the user tests.
"""),
    ("paying by bank transfer", """
S: For yearly plans only. We send an invoice with thirty days to pay, and the account stays active during that time. Stripe supports it, we just never turned it on.
A: This is huge for schools. Maybe a third of them have told us they can't pay by card.
Y: And if they don't pay within thirty days?
S: Reminders at thirty, forty-five and sixty days, and then Anna's team calls them. We don't lock out a school because an invoice is sitting in somebody's in-tray.
"""),
    ("tax IDs on invoices", """
S: Business customers in the EU enter their VAT number and get reverse-charge invoices, which is what their accountants expect. Stripe checks the number is valid. Customers in the UK and Switzerland, the same with their own numbers.
Y: Is this the thing finance keeps asking about?
S: Part of it. They also want the right company on the invoice, which is a bit further down.
"""),
    ("currencies", """
S: Dollars and euros, like today. Pounds would be nice, but it means a third set of prices to keep in step. I'd leave it until someone asks with a real deal.
M: Two UK schools asked last month.
S: Then let's talk about it after the go-live. It's not hard, it's just one more thing to maintain.
"""),
    ("the right company on the invoice", """
S: EU customers should be invoiced by our EU company, everyone else by the US one. Today it's all the US one, and some EU customers can't book that in their accounts. The fix is either two Stripe accounts, or one account with two invoice templates. Finance prefers the second.
Y: Then the second.
"""),
    ("moving existing customers over", """
S: Fourteen hundred and ten teams. We'll do a dry run in the first half of February against a copy of the data, compare every team's new seat count with the old one, and look by hand at any team whose bill changes by more than twenty percent.
A: And we tell those customers before, not after.
S: Yes. Anyone whose bill goes up gets an email before the go-live, with the new amount.
Y: How many do you think that is?
S: My guess is about three hundred teams pay for fewer seats than they use. Their bills will go up.
A: That's the part I'm worried about.
"""),
    ("changing the price on a date", """
S: Whatever we decide next week, the new setup has to switch the price on a given date for monthly plans, and at renewal for yearly plans. I've built it so the date is a setting, not a code change.
M: Good. I don't want the price to depend on someone deploying at midnight.
"""),
    ("failed payments", """
S: Today, when a card payment fails, the account is locked straight away. That's how a café chain got locked out on a Saturday morning last month. The new rule: three retries over a week, emails to the billing contacts, then a fourteen-day grace period where everything works but there's a banner, and only then read-only. Never deleted.
A: Thank you. That Saturday was the worst ticket of my year.
"""),
    ("moving from Team down to Starter", """
S: A customer can do that at renewal. They lose the Team features, like approvals and reports, but no data is deleted. If they come back, everything is still there.
P: Do we tell them what they'll lose before they confirm?
S: Yes, a list on the confirmation screen. Iris has a design for it.
"""),
    ("invoices in the customer's language", """
S: English, French, German and Spanish, the same languages as the app. Stripe handles most of it, we only need to translate our own lines.
M: I can get those translated along with the website copy.
"""),
    ("a revenue dashboard for us", """
S: Finance wants monthly revenue by plan and by currency, and how many seats we gained and lost each month. It's mostly a report on the Stripe data. Low priority, but cheap if we do it while we're in there.
Y: Do it last, and only if February goes well.
"""),
]

M4_TICKETS = """
A: Can I add what customers actually say? I pulled ten recent billing tickets. It makes the list feel real.
Y: Please.
A: First one, from a café chain: "Why do we pay for thirty seats when only twenty-two people work here?" They had eight people who left in the summer, and nobody removed them.
S: Automatic counting fixes that one completely.
A: Second, a school district: "Can we get one invoice for all fourteen schools instead of fourteen invoices?"
S: That's not on the list. It's a bigger change: one bill for several accounts.
Y: Let's note it as a request and not promise it for Q1.
A: Third: "I removed six people in March and we kept paying for them until June." That's a monthly customer, so that one's on us.
S: Also fixed by automatic counting.
A: Fourth: "Our accountant needs our VAT number on the invoices. Can you resend the last twelve with it?"
S: Once we have tax IDs, we may be able to make old invoices again with the number on them. I'll check whether Stripe allows that.
A: Fifth, a head teacher: "Can our school business manager see the invoices without being the owner of the account?"
P: That's the billing admin role.
A: Sixth: "Our finance office doesn't do cards. How do we pay?" We get that one about twice a week from schools.
M: I think I've lost at least two school deals over that one.
A: Seventh, a garden centre: "Our card expired and the whole team was locked out on a Monday morning. Nobody could see their shifts."
S: The grace period.
A: Eighth: "Why does the invoice say Bluefin Inc. when our contract is with the European company?"
S: The invoice templates.
A: Ninth: "Can you send the invoices to our accounts address instead of to me? I'm not the one who pays them."
Y: Several billing contacts. Good, everything so far is covered except the district one.
A: And the last one, a sports club: "We have sixty volunteers who help out on two weekends a year. Do we really pay for all of them every month?"
S: With automatic counting, only in the months when they're active.
A: But in those months it's sixty seats for a couple of days. They'll still find that expensive.
Y: That's a real question, and I don't have an answer today. Let's keep it as an open question for the billing design: seasonal volunteers.
P: I've noted it.
Y: So, billing. The go-live is in the last week of February, Sam owns it with Ade, the dry run is in early February, and there are two open things: one invoice for a district, and the seasonal volunteers.
Y: Anna, while we're on money: the renewals in Q1. Which ones matter?
A: There are eight I'm watching. All yearly plans, all coming up between January and March.
A: First, Hillside Academy Trust. Five schools, about six hundred seats, renewing at the end of January. They're happy, but their finance director changed, and the new one wants to look again at every software contract. Mostly it's the bank transfer question. If we could say yes to bank transfer by then, it would be an easy renewal.
S: Bank transfer won't be live before the end of February.
A: I know. For them I'll do it by hand, the old way, one more time.
A: Second, Oakridge Leisure, the gyms and pools. Two hundred and forty seats, in February. They've already asked about the price change. I'd like Marc to join that call.
M: Sure.
A: Third, the city council's school meals service. A hundred and ninety seats, in March. They need the updated data processing agreement first.
A: Fourth, Brightwater Hotels. Three hundred seats, in January. Very happy, and they want to add two more hotels. That's a good one.
Y: Great. Make sure someone thanks them properly.
A: Fifth, Northgate, the school on the interview list. Eighty seats, in February. No risk, but I'd rather we didn't interview them in the week of their renewal.
P: Noted, I'll plan around it.
A: Sixth, the ski school group in Savoie. A hundred and ten seats, but seasonal. They renew in March, and they've asked whether they can pay only for the winter months.
S: That's the seasonal question again, like the sports club.
Y: The same open question, then. Let's not invent a special deal before we've thought it through properly.
A: Seventh, Lakeside Garden Centres. Sixty seats, in January. They're the ones who got locked out when their card expired. They're still a bit sore about it.
Y: Then they hear from us before the renewal, not after. Tell them about the grace period that's coming.
A: And eighth, Westfield College. Four hundred and fifty seats, in March. This is the big one. They're comparing us with two others, and the mobile app is on their list of must-haves.
M: Then they get an invitation to the launch, and a personal demo of the app in January.
Y: Yes. Anna, can you keep this list in the doc and update it every month?
A: Will do.
"""

M4_OFFLINE = """
Y: Goal three, offline mode research. Priya, this one's yours.
P: Yes. First, the word "research" is doing a lot of work here, and I want to be honest about it. We are not building offline mode in Q1. We're finding out whether we should build it, for whom, and roughly what it would cost. At the end of the research we should be able to decide: build it in the summer, build a small part of it, or don't do it.
M: Why now, though? Customers ask for lots of things.
P: Three reasons. First, the schools. A lot of them have terrible signal in parts of their buildings: sports halls, basements, old buildings with thick walls. Staff open the app to check where they should be and get nothing. Second, the outdoor teams: sports clubs, festivals, markets, the ski schools in the Alps that started using us this winter. Third, the competitors. Two of the five we compare ourselves with launched some offline support this year.
S: And it's the kind of thing that's very expensive to add late. If we ever want it, the sooner we know, the better we can design the API and the app for it.
Y: That's the main reason for me, honestly. Not that we build it soon, but that we don't make it impossible by accident.
A: From the support side, I'd say it's a top-ten request but not top three. People complain about signal maybe twice a week.
P: Which is why it's research and not a project.
Y: What does done look like for the research?
P: A short document with three things. Who needs offline, and what exactly they need to do without signal, from interviews. What it would take technically, with a recommended approach, from a spike. And a recommendation: build it, build a small part, or don't, with a rough estimate.
Y: Who's involved?
P: Me for the interviews and the document. Sam, or whoever is on the API, for the technical spike. And Lena for the app side, for a few days.
S: I'll say it now: my January and February are billing.
P: I know. That's why I'd like to talk about timing in the capacity part, not now.
Y: Fine. Let's go through the questions you want the research to answer.
"""

M4_QUESTIONS = """
P: First: who actually loses signal, and where? I want real places, not "sometimes". In the support tickets I found twenty-three customers who mentioned signal. I'd like to interview twelve of them.
A: I can help you pick. Some of them love to talk, some will never answer.
P: Second: what do they need to do while they're offline? My guess is that ninety percent of it is "see my rota", which we already do. The real question is whether anyone needs to change things offline, like swapping a shift, or a manager moving people around.
S: That's the expensive part. Reading is cheap. Writing offline is where everything gets hard.
P: Third: how long are people offline? A few minutes in a sports hall is very different from three days on a festival site.
Y: The ski schools would be days, I'd guess.
P: Probably hours. They're up a mountain all day and back down at night. That's one of the things I want to hear from them.
P: Fourth: what happens when two people change the same thing while one of them is offline? A manager moves a shift on the web while a staff member swaps it on a phone with no signal.
S: That's the core technical question. The options are: the server always wins, the last change wins, or we show a conflict and ask someone. Each one has a cost.
M: Asking someone sounds terrible to me, as a user.
S: It usually is. But silently losing a change is worse.
P: Fifth: how much data has to be on the phone? For one staff member it's tiny. For the manager of a school with two hundred staff who wants the whole term, it's more, but still small. The real question is attachments, the documents people put on shifts.
S: I'd leave attachments out of offline completely.
P: Sixth: security. If the data is on the phone and the phone is lost, what's on it? Names, shifts, maybe colleagues' phone numbers. We'd need encryption on the device, and a way to wipe it when someone leaves.
A: The schools will ask about that before anything else. Staff data on personal phones is a big topic for them.
P: Seventh: which technical approach. Sam, you know this better than me.
S: Roughly two families. One, we build it ourselves: the app keeps a local copy and a queue of changes, and the server decides. Two, we use one of the sync engines that do this for you, where changes are merged automatically. The second is more powerful and more work to adopt. I'd like the spike to try both on one small thing, like availability, and compare.
P: Eighth: is it only the mobile app, or the web app too? My instinct is mobile only, because the people without signal are on phones.
Y: Agreed, for now. Let's not make the research bigger than it needs to be.
P: Ninth: what it means for the API. If we ever build it, the apps need a way to ask "what changed since this moment" instead of loading everything again.
S: Which, by the way, would also help the month view and the load from the apps. So part of that work pays off even if we never do offline.
Y: Good. Write that down, it's an argument.
P: And tenth: how we'd test it. Bad signal is hard to test. Kofi has an idea for a test setup where we control the network conditions.
Y: Okay, good list.
P: And very quickly, what the competitors do. I looked at six of them.
P: Rotaworks launched offline in the spring. You can see your rota and clock in without signal, and the clock-in is sent when you're back online. You can't swap shifts offline.
P: Crewdeck has had read-only offline for years, the same as what we already have. Nothing more.
P: Planwise does full offline editing for managers, on tablets only. The reviews of their app complain about lost changes, which is interesting.
S: That's the conflict problem, in practice.
P: Stafflane has nothing offline. Their app just shows an error.
P: Timeloom lets staff request swaps offline, and the requests are sent later. If the shift was taken in the meantime, you get a notification that it didn't work.
A: That's quite a nice compromise, actually.
P: And Tandem Rota announced offline mode in September, for "next year". Nothing to see yet.
M: So nobody really does it well.
P: Which is either an opportunity or a warning.
Y: Before we leave offline: who are the twelve people you want to interview?
P: I have a first list. Anna, stop me if you think someone's wrong.
P: Two secondary schools with old buildings, Northgate and St Columba's. Both mentioned the sports hall in their tickets.
A: Northgate's office manager will talk for hours, in a good way.
P: A primary school whose site is split over two buildings, Ashford Lane. Staff walk between them all day, and one building has no wifi.
P: Two ski schools in the Alps, one French and one Austrian.
Y: Can you do those in English?
P: The Austrian one, yes. The French one, Marc, could you join me?
M: Avec plaisir. Happy to.
P: A rugby club with volunteers at weekend tournaments, Kingsmead. Their pitches are outside the town and the signal is terrible.
P: Two event companies. One runs markets every weekend, the other runs three big festivals in the summer.
P: The café chain that runs the cafés on the ferries. Their staff lose signal for an hour at a time, several times a day.
S: That's a good one. It's a clean case: regular, predictable gaps.
P: A garden centre with a big outdoor area and a warehouse where nothing works.
P: A cleaning company whose staff work at night, often in office basements.
P: And one customer who has never mentioned signal at all, as a control. Anna suggested a café chain in the city.
A: Because otherwise we only hear from the people who already want it.
P: So that's twelve: two secondary schools, one primary, two ski schools, the rugby club, two event companies, the ferry cafés, the garden centre, the cleaners and the control.
Y: Good mix. How long is each interview?
P: Forty-five minutes on video, with a short screen share of how they use Bluefin today. I'll record them, with their agreement, and share the notes.
Y: Okay. So, offline research: Priya owns it, interviews and a spike, and a document with a recommendation at the end. When, we decide in capacity.
"""

M4_TARGETS = """
Y: Before capacity, targets. For each goal: how will we know at the end of March that it went well?
P: For the mobile launch: thirty percent of staff users who signed in on the web in March also used the app. A rating of at least four and a half in both stores. Crash-free sessions above 99.5 percent.
M: And I'd like a number for managers, not only staff. Twenty percent of managers approving at least one swap in the app.
Y: Fine, add it.
S: For billing: nobody charged wrongly at the migration, and if someone is, it's fixed within a day. And invoice tickets down by half by the end of March, compared with November.
A: Half is ambitious. I'll take it.
Y: And schools paying by bank transfer without having to write to us.
S: Yes, add that.
P: For offline: twelve interviews done, the spike done on availability, and the document with a recommendation, presented in a decision meeting.
Y: When?
P: That depends on capacity.
Y: Right.
"""

M4_DEPENDENCIES = """
Y: Before capacity, dependencies. That's what usually breaks a plan, not the work itself.
P: I listed them. One: the billing screens need Iris, and she's on the launch until the middle of January. So the billing pages can't be designed before the eighteenth, unless she does them in December.
Y: Can Ade build the pages from her old designs, and she polishes them after?
S: That's how we did the reports tab. It worked.
P: Okay, Ade starts from the old designs. Two: anything on mobile that needs the API needs Sam, and Sam is on billing from the middle of January. So the API work for the first app update has to be agreed before the end of launch week.
S: Yes. Send me the list by the eighth, and I'll do what I can in the buffer week.
P: Three: offline research needs Sam and Lena for the spike, and they're the two busiest people in the company.
Y: We'll come back to that at the end.
P: Four: finance, for the invoice templates and the EU company. They need to tell us what has to be on an invoice by the middle of January, or billing waits for them.
Y: I'll ask them this week. Five?
P: Five: legal, for the privacy labels and the school agreements. They're slow in December, so I'll send them everything at once next week.
A: And six, from me: my team's training depends on the release candidate. If the candidate slips, the training slips, and then the articles.
P: Noted. That's the chain: the candidate, then training, then the articles, then the launch.
"""

M4_CAPACITY = """
Y: Right, capacity. This is the part Sam asked us to finish. Let's go week by week through Q1. Priya, you have the sheet?
P: Yes. I'll say the week and what's planned. Shout if anything's wrong.
P: The week of the fourth of January. Everyone's back on Monday the fourth, except Anna, who's back on the Tuesday. It's launch week: the seventh is launch day. Sam is on launch support and the API, Lena's team on the apps, and Anna's team on the queue, with the extra people.
S: And billing doesn't start until the launch is out. I'll do nothing else that week.
A: My two extra people start on the fourth as well, so they get a day of training on the Monday, before the launch.
P: The week of the eleventh. The week after the launch. I'd keep it as a buffer for fixes. Lena's team on whatever comes in, and Sam starts billing in the second half of the week if the launch is calm.
M: I'll have the first launch numbers by Friday the fifteenth.
Y: And the database upgrade on the Sunday at the end of that week?
S: The seventeenth, yes, if the launch is calm. Otherwise the twenty-fourth.
P: The week of the eighteenth. Billing starts properly: Sam on seat counting and proration, Ade on the billing pages two days a week. Lena's team starts the first release after the launch: colleagues' shifts and the faster month view.
Y: And whatever accessibility fixes didn't make the launch, if any.
P: Noted. The week of the twenty-fifth. Billing continues: invoices, PO numbers, tax IDs, the company on the invoice. Anna's team starts writing the billing help articles.
A: And I'd like to pick the customers for the migration testing that week.
P: The first of February. Billing: bank transfer, failed payments, the billing admin role. The first app update goes to the stores at the end of the week, if all goes well.
S: I'd like a code freeze on billing on Friday the fifth, so the dry run the week after tests something stable.
Y: And the first goals check is on Monday the first. Thirty minutes, as we said.
P: The eighth of February. The migration dry run on a copy of the data, Sam and Ade. Anna's team checks the teams whose bill changes a lot. Two-step sign-in becomes required for admins that week too, so the warning email goes out in early January.
A: And I'm at the schools conference in Birmingham on the ninth and tenth, with Marc.
M: We have a stand this year. A small one.
P: The fifteenth of February. Winter holidays for a lot of schools. Fixes from the dry run, and the emails to the customers whose bill goes up. Lena is off that week and the next, her team covers.
S: If the dry run shows something big, this is the week that absorbs it. And if it's really bad, the go-live moves, and we say so by the twelfth at the latest. I'd rather move it than charge people wrongly.
Y: Agreed. Nobody gets a medal for going live on the planned day with wrong invoices.
P: The twenty-second of February. The new billing goes live on Tuesday the twenty-third. Everyone who touches billing is around that week, no holidays.
S: I'd like the go-live early in the week, so we have the rest of the week to fix things.
A: My team will be on the queue from seven that morning, in case the first invoices confuse people.
Y: Tuesday it is.
P: And then March. The weeks of the first, the eighth, the fifteenth, the twenty-second and the twenty-ninth. Right now nothing is planned beyond Lena's team on the apps and Sam on the billing clean-up. This is where offline research would go, and also where everything that slipped would go.
Y: Let's leave March open for now and come back to it at the very end, once we've looked at the risks. I don't want to decide it before we know what could slip.
S: Fine by me.
P: Okay, March is parked.
"""

M4_RISKS = [
    """
Y: One: Apple rejects the app.
P: The usual reasons are account deletion and sign-in. We have account deletion in the settings, and it really deletes the account, I checked. Because we offer Google sign-in, we also have to offer Sign in with Apple, and we do. So I think we're fine, but it's Apple.
S: The other one is when they think an app is "just a website". Ours isn't, but the notes for the reviewer should explain the notifications and the swaps.
""",
    """
Y: Two: Sam is on both the mobile API and billing, so if anything goes wrong, he's the bottleneck.
S: Yes. I'd like Ade to learn the API side in December, so he can cover small things in January.
P: And we keep the launch-week rule: no billing work until the launch is out.
""",
    """
Y: Three: the billing migration charges someone wrongly.
S: The dry run is the main protection. And for the first month, every invoice over a certain amount is held for a manual check before it goes out.
A: I'd like a list of every customer whose bill changes by more than twenty percent, the day before the go-live.
S: You'll have it.
""",
    """
Y: Four: January support. The schools coming back, the launch, the price change.
A: That's my biggest worry. Three things land on the queue in the same fortnight. The temp helps. And I'd like the emails about the price to go out in December, not January, so the questions come before the launch.
M: That's the plan. They go out in early December.
""",
    """
Y: Five: the price change and the launch get mixed up in customers' heads. "They're raising prices and pushing an app on us."
M: I'll keep them apart. Different emails, different weeks, and the launch email doesn't mention plans at all.
""",
    """
Y: Six: hiring the second mobile engineer slips.
P: There are three candidates in the final round. If we make an offer in early December, with notice periods they start in February at the earliest. So it doesn't change Q1 much either way, but it changes Q2 a lot.
""",
    """
Y: Seven: offline research turns into building offline mode without anyone deciding to.
P: That's fair, and I'd be the one to blame. The rule is: the research ends with a document and a decision meeting, and nobody writes production code for offline before that.
S: Spike code gets thrown away. I'm saying it out loud now, so nobody ships it.
""",
    """
Y: Eight: the Android crash rate doesn't get to 99.5.
P: Then we have a choice: hold back Android, or launch anyway. I'd decide on the first of December, from the numbers. Not now.
Y: Agreed, the first of December.
""",
    """
A: Can I add one? The penetration test. If it finds something serious in December, it lands right on the submission date.
S: It's booked for the first week of December. If they find something, we fix it before we submit. That's another reason to keep the fifteenth as the latest date, not the target.
Y: Good. Anything else? No? Then that's risks.
""",
]

M4_SECURITY = """
Y: One more topic before other business, because it touches all three goals: security, and the school contracts.
S: The penetration test is booked for the first week of December, on the API and both apps. The results come about a week later. Anything serious gets fixed before we submit, anything medium goes into January.
A: And the schools. Three districts have asked us to sign updated data processing agreements before the next school year. Two of them also want to know where the mobile app sends data.
Y: Where does it?
S: To our API, in the EU region, plus the crash reports and the analytics, also in the EU. Nothing else. No ad networks, nothing.
A: Then I'd like that as one paragraph I can paste.
P: It'll be in the answers I'm drafting for the schools.
S: There's also data retention. We keep a deleted team's data for ninety days, then delete it for good. One district asked for thirty. That's a setting per account I can add in Q1, it's small.
Y: Add it, but after the billing go-live.
A: The district can wait, they said so.
S: And the last one: making two-step sign-in required for admins in February. The districts asked for that too, so it helps there as well.
Y: Sam, you also said you had a short list of technical work that isn't part of any of the three goals.
S: Yes, five things. None of them is exciting, but each one will bite us later.
S: First, the background jobs. The queue that sends emails and notifications is the old one, and it's why the swap emails were late twice last month. Moving to the new queue is about three days.
S: Second, the flaky tests. About fifteen tests fail now and then for no reason, so people run them again until they pass, and one day a real failure will slip through. I'd like a day a month for that.
S: Third, logging. When something goes wrong in the apps, we can't follow a request from the phone to the database. Adding a request ID everywhere is a day or two, and it would have saved me a whole day on the rate limit problem in the beta.
S: Fourth, the web framework upgrade. We're two major versions behind. It's not urgent, but every month makes it harder.
S: And fifth, the staging environment. It doesn't have realistic data, which is why the migration dry run has to use a copy of production. I'd like an anonymised copy we can refresh every month.
Y: How much is that in all?
S: About eight days, spread over the quarter. The queue and the logging before the launch, the rest whenever there's a gap.
Y: Do the queue and the logging, and keep the rest for quiet days. I don't want any of it to push something out of the three goals.
S: That's fair.
"""

M4_OTHER = """
Y: Okay, other business. Anna, the holiday rota.
A: Yes. Between the twenty-fourth of December and the first of January, I'd like two people on support every working day, with half days on the twenty-fourth and the thirty-first. I have volunteers for everything except the thirtieth.
P: I can do the thirtieth, if someone shows me the tools again.
A: Deal. Thank you.
S: And for engineering on call: I'm on from the twenty-eighth to the thirtieth, Lena the thirty-first and the first. Before that it's the normal rota.
Y: Thanks, both. Marc?
M: Two things. First, I'd like to start a small customer group. Eight customers, mostly schools, a couple of shops and a sports club. We meet every two months for an hour, and they see things before everyone else. It's cheap, and I think it would help Priya too.
P: It would. Especially for offline. I'd love the first session to be about that.
Y: Do it. Keep it small, and don't promise them anything in the sessions.
M: Second, the website. The mobile launch needs a page about the app, and the homepage still shows screenshots from last year. I'd like a day of Iris's time in December.
P: Iris is the bottleneck for everything, just so we're aware. She's on the app, the dark mode colours, the billing screens, and now the website.
Y: Then let's be explicit about her order. Launch work first, the billing screens second, the website third. And Priya, you mentioned the design system.
P: Yes. Iris would like one day a week in Q1 for the design system, so the web and the app share the same colours and components. It saves time later, but it's always the first thing to go when we're busy.
Y: Let's say yes, but starting the week of the eighteenth of January, after the launch.
P: Fair.
Y: And from me, hiring. The budget is approved for two people in Q1: the second mobile engineer, and a backend engineer. The mobile one is in the final round, as Priya said. The backend role I'd like to open in January. Sam, I'd like your help writing it.
S: Happy to. Someone who has done payments before would be ideal.
Y: Agreed. And the board. I send them an update every month. For Q1 I'd like to report on the three goals with the targets we just agreed, and nothing else. Priya, can the dashboard show those numbers by the end of January?
P: The mobile ones, yes, once the analytics events are in. The billing ones come from Anna's ticket tags. Offline is just a status.
A: I'll make sure the tags are right. Today half the billing tickets are tagged "other".
Y: Thanks. And last, Lyon. The office opens on the first of December, and three people start there on the second: two in support, so French-speaking customers get answers in French, and one in sales. The equipment is ordered.
A: The two support people will join the launch training too, so they're up to speed by the time the app is out.
M: I'd like the French sales person to join the calls with the French ski schools.
Y: Good idea. And we'll do a small opening there in January, all of us, once the launch is out.
P: Will there be wifi?
Y: Very funny. Yes, there will be wifi. Okay, I think that's it for other business.
"""

M4_WRAP = """
Y: We're nearly at time. Let me sum up, and then we come back to March.
Y: Three goals for Q1. One, the mobile launch on 7 January, on both stores. Priya owns it with Lena, Sam on the API, Marc on the launch communication, Anna on support. Clock-in is out. We decide on Android on the first of December, from the crash rate. Two, Team plan billing, live on the twenty-third of February. Sam owns it with Ade, with the dry run in early February. Three, offline mode research, owned by Priya: interviews, a technical spike, and a document with a recommendation. No production code.
P: Yes.
Y: And March, which we parked. Now that we've seen the risks, here's what I think. The first half of March is where the billing clean-up goes, and anything that slips from February. Sam isn't free before that anyway. Offline research can go after that. Priya, how much do you need?
P: Ideally more. But realistically, the interviews can be done in a short burst if Anna helps me book them in February, and the spike is small if Sam and Lena each give it a few days. So I can live with the second half of March.
S: That works for me. After the go-live I'm happy to spend a few days on the spike. It's the fun part, too.
A: I'll help book the interviews in February, so they're ready.
M: Fine by me.
Y: Okay. Priya, say it once, so it's clear in the notes.
P: offline mode research gets two weeks in March.
Y: Good. Second half of March, then. Thank you, all. That was a good one. The notes will be in the doc this afternoon.
M: Thanks, bye.
S: Bye, all.
A: Thanks. Bye.
"""

CHECKABLE_LINE = "Priya Shah: offline mode research gets two weeks in March."

NUMBERS = ("one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "eleven", "twelve",
           "thirteen", "fourteen", "fifteen", "sixteen", "seventeen", "eighteen", "nineteen", "twenty",
           "twenty-one", "twenty-two", "twenty-three", "twenty-four", "twenty-five", "twenty-six", "twenty-seven")

# How Priya brings up a launch checklist item, and how she hands it to its owner when someone else answers.
CHECK_INTROS = ("{ref}, {title}.", "Next, {ref}: {title}.", "{ref} is {title}.", "Then {title}, that's {ref}.",
                "Okay, {ref}, {title}.", "Moving on. {ref}, {title}.", "Number {n}, {title}.", "{Title}. That's {ref}.")
HAND_OFFS = ("{who}?", "{who}, that's yours.", "Over to you, {who}.", "{who}, where are we?", "{who}?")
# How Sam brings up a billing requirement and a Q4 leftover's introduction.
REQ_INTROS = ("Number {n}: {title}.", "{N}, {title}.", "Next is {title}.", "Then {title}.", "{N}: {title}.",
              "After that, {title}.")
LEFTOVER_INTROS = ("{N}, {title}.", "Next, {title}.", "Number {n}, {title}.", "Then {title}.")
# A short nod between items (never twice in a row, never right after the same person spoke).
NODS = {"Y": ("Okay.", "Good.", "Thanks.", "Makes sense.", "Fine.", "Okay, good.", "Clear.", "Right.", "Good, thanks.",
              "Sounds good.", "Okay, next."),
        "P": ("Okay.", "Good.", "Noted.", "Thanks.", "Got it.", "Okay, next one.")}


def _first_speaker(block):
    return block.strip().split(":", 1)[0]


class Bag:
    """Phrasings handed out evenly: each one once before any comes back, never the same one twice in a row."""

    def __init__(self, options, rnd):
        self.options, self.rnd, self.left, self.last = list(options), rnd, [], None

    def pick(self):
        if not self.left:
            self.left = self.options[:]
            self.rnd.shuffle(self.left)
            if len(self.left) > 1 and self.left[0] == self.last:
                self.left.append(self.left.pop(0))
        self.last = self.left.pop(0)
        return self.last


def _items(talk, rnd, speaker, first_intro, intros, items):
    """A list gone through item by item: an intro by ``speaker`` (a hand-off when the owner answers), the written
    discussion, sometimes a nod. When the same person would carry on into the next item, someone nods in between."""
    intro_bag, hand_bag = Bag(intros, rnd), Bag(HAND_OFFS, rnd)
    nods = {code: Bag(options, rnd) for code, options in NODS.items()}
    for n, (fields, block) in enumerate(items, 1):
        fields = dict(fields, n=NUMBERS[n - 1], N=_cap(NUMBERS[n - 1]), Title=_cap(fields["title"]))
        intro = (first_intro if n == 1 else intro_bag.pick()).format(**fields)
        first = _first_speaker(block)
        if first != speaker:
            intro += " " + hand_bag.pick().format(who=SPEAKERS[first].split()[0])
        if n > 1 and (talk.last_speaker() == SPEAKERS[speaker] or rnd.random() < 0.35):
            nodder = "Y" if talk.last_speaker() != SPEAKERS["Y"] and speaker != "Y" else "P"
            if talk.last_speaker() != SPEAKERS[nodder] and nodder != speaker:
                talk.say(nodder, nods[nodder].pick())
        talk.say(speaker, intro)
        talk.block(block)


def _cap(s):
    return s[:1].upper() + s[1:]


def m4_transcript():
    rnd = random.Random(20261112)
    t = Talk()
    t.block(M4_OPENING)
    t.block(M4_Q4)
    t.block(M4_LEFTOVERS_INTRO)
    _items(t, rnd, "P", "First, {title}.", LEFTOVER_INTROS,
           [({"title": title}, block) for title, block in M4_LEFTOVERS])
    t.block(M4_MOBILE)
    _items(t, rnd, "P", "First, {ref}, {title}.", CHECK_INTROS,
           [({"ref": ref, "title": title}, block) for ref, title, block in M4_CHECKLIST])
    t.block(M4_MOBILE_END)
    t.block(M4_LAUNCH_COMMS)
    t.block(M4_SUPPORT_READY)
    t.block(M4_BETA_REQUESTS)
    t.block(M4_BILLING)
    _items(t, rnd, "S", "One: {title}.", REQ_INTROS,
           [({"title": title}, block) for title, block in M4_BILLING_ITEMS])
    t.block(M4_TICKETS)
    t.block(M4_OFFLINE)
    t.block(M4_QUESTIONS)
    t.block(M4_TARGETS)
    t.block(M4_DEPENDENCIES)
    t.block(M4_CAPACITY)
    t.say("Y", "Risks. Let's do this quickly. I'll name the ones I have, and you add yours.")
    for block in M4_RISKS:
        t.block(block)
    t.block(M4_SECURITY)
    t.block(M4_OTHER)
    t.block(M4_WRAP)
    return t.text()


M4_NOTES = """
## Summary
The Q1 roadmap planning brought together You, Anna Petrova, Marc Dubois, Sam Lee and Priya Shah for an hour and a half. After a short look back at Q4 (active teams up from 1,240 to 1,410, monthly churn down from 2.6% to 2.1%, two database outages in October and the loss of Westbrook's 400 seats), the team sorted the ten leftovers from Q4 and agreed three goals for Q1: the mobile app launch, Team plan billing, and offline mode research.

The mobile launch is planned for 7 January on iOS and Android together, with a release candidate by 10 December and store submission by 15 December at the latest; Priya walked through the 24-item launch checklist, and clock-in with location was taken out of the first release. Sam went through sixteen billing requirements, from counting seats automatically to bank transfers for schools, with the new billing going live on Tuesday 23 February after a dry run in early February. Offline mode is research only in Q1: customer interviews, a technical spike and a recommendation, with no production code.

Capacity was planned week by week for January and February; March was parked during that review and taken up again at the very end of the meeting. The main risks named were Apple's review, Sam being needed on both the mobile API and billing, the migration charging someone wrongly, January support load, and the price change landing close to the launch.

## Key decisions
- The three Q1 goals: the mobile app launch, Team plan billing, and offline mode research.
- Mobile: both stores launch together on 7 January; release candidate by 10 December; submission by 15 December at the latest.
- Launch "done": both apps live, existing accounts sign in, rota, swaps, availability and notifications work, crash-free above 99.5% in the last week of the beta, analytics from day one, help articles written and support trained.
- Clock-in with location is out of the first release and planned for the spring.
- The VoiceOver problem on the rota grid is a must-fix for the launch.
- Whether Android launches with iOS is decided on 1 December, from the crash rate.
- A seat is a member who signed in or had a shift in the billing period; added seats are prorated, removed seats count from the next renewal.
- Bank transfer for yearly plans, with reminders at 30, 45 and 60 days; a school is never locked out over an unpaid invoice.
- Failed card payments: three retries over a week, then a 14-day grace period, then read-only; nothing is deleted.
- The new billing goes live on Tuesday 23 February, after a code freeze on 5 February and a dry run in the week of 8 February.
- Offline mode in Q1 is research only, for the mobile app only; spike code is thrown away.
- Q4 leftovers: the notification settings page, public holidays and the setup checklist ship in December; the old reports page goes in January; the hourly rates import is kept for February; two-step sign-in becomes required for admins in February; the Postgres upgrade is a Sunday in January; the Slack integration, the formatted Excel export and the partner API are dropped from Q1.
- Iris's order of work: launch first, billing screens second, the website third; one day a week on the design system from 18 January.
- How the quarter is run: three goals, each with a written "done"; anything new goes on a Q2 list unless You and Priya call it an emergency (then something else goes out); a 30-minute check on the goals on the first Monday of each month.
- Launch communication: a web app banner, the owners' and admins' email, the staff email in the afternoon, a blog post with a 30-second video, a poster for schools; about 2,000 for store ads; no press release.
- Of Sam's five technical items, only the new job queue and request logging are done before the launch; the rest fill quiet days.
- A per-account data retention setting (a district asked for 30 days instead of 90) comes after the billing go-live.

## Action items
- [ ] Write the list of what is not in the launch, for marketing (Owner: Priya Shah)
- [ ] Add "analytics from day one" to the launch definition (Owner: Priya Shah)
- [ ] Check the store privacy labels against the privacy policy with legal (Owner: Priya Shah, Due: next week)
- [ ] Fix the Android notification channels (Owner: Lena, Due: end of November)
- [ ] Raise the token refresh rate limit and add a back-off in the app (Owner: Sam Lee)
- [ ] Fix the website settings that break Android links into the app (Owner: Marc Dubois, Due: this week)
- [ ] Tell the app when availability changes, through the shift-change push (Owner: Sam Lee)
- [ ] Give a clear message when someone else took a shift first (Owner: Sam Lee)
- [ ] Move the apps to refresh on push and load test it (Owner: Sam Lee, Due: first week of December)
- [ ] Walk Kofi through a release (Owner: Sam Lee)
- [ ] Send the numbers for a temp on the support queue in January (Owner: Anna Petrova)
- [ ] First drafts of the launch email and the blog post, with a 30-second video (Owner: Marc Dubois, Due: early December)
- [ ] Get the billing lines translated with the website copy (Owner: Marc Dubois)
- [ ] Check whether Stripe can make old invoices again with a VAT number (Owner: Sam Lee)
- [ ] Teach Ade the mobile API side (Owner: Sam Lee, Due: December)
- [ ] Help Priya pick and book the customers to interview (Owner: Anna Petrova)
- [ ] Send a list of every customer whose bill changes by more than 20%, the day before the go-live (Owner: Sam Lee)
- [ ] Decide on the Android launch from the crash rate (Owner: Priya Shah, Due: 1 December)
- [ ] Start the customer group of eight customers (Owner: Marc Dubois)
- [ ] Write the backend engineer job description (Owner: Sam Lee, Due: January)
- [ ] Cover the support rota on 30 December (Owner: Priya Shah)
- [ ] Run two training sessions on the release candidate for support (Owner: Priya Shah, Due: 16 and 17 December)
- [ ] Keep a daily known-issues list in the launch channel during launch week (Owner: Priya Shah)
- [ ] Put the launch-week escalation phone numbers in the support handbook (Owner: Sam Lee)
- [ ] Draft the answers for schools (staff phones, data, iPads, where the app sends data) with legal (Owner: Priya Shah)
- [ ] Make the staff-room poster with a QR code (Owner: Marc Dubois)
- [ ] Ask finance what has to be on an invoice (Owner: You, Due: this week)
- [ ] Send legal the privacy labels and school agreements in one go (Owner: Priya Shah, Due: next week)
- [ ] Send Sam the API work needed for the first app update (Owner: Priya Shah, Due: 8 January)
- [ ] Keep the list of Q1 renewals in the doc and update it every month (Owner: Anna Petrova)
- [ ] Invite Westfield College to the launch and give them a personal demo (Owner: Marc Dubois, Due: January)
- [ ] Fix the billing ticket tags so the dashboard can count them (Owner: Anna Petrova)

## Open questions
- One invoice for a school district with several schools: asked for, not planned for Q1.
- How to bill seasonal volunteers and seasonal teams (the sports club, the ski school group in Savoie that asks to pay only in winter).
- Whether to add pounds sterling after the go-live (two UK schools asked).
- Whether a proper tablet layout is worth about three weeks of work: measured from launch day.

## Discussion
### Q4 so far, and how Q1 is run
- Sign-ups up 30% on Q3, partly back-to-school; the reporting tab is used by 38% of Team accounts, mostly the hours report.
- People don't trust the cost report because hourly rates are out of date: a data problem more than a feature problem.
- Support tickets per 100 teams fell from 9 to 7 a month, 90% answered within two hours; only invoice tickets went up. NPS is 41, up from 34.
- Last quarter had five goals and finished two: too many goals, no written "done", and no capacity plan.
### Leftovers from Q4
- Ten unfinished items were each kept, dropped or scheduled (see Key decisions); the payroll export is close to the top of the list for Q2 planning.
### Mobile launch: scope and checklist
- 61 testers from 12 customer teams; the app does the rota, swaps, availability and push notifications.
- In the beta, about 70% of testers open the app on a working day, 210 swaps were made in it, and 78% of rota-change notifications are opened within an hour.
- The store name is "Bluefin Rota" ("Bluefin" is taken); the app asks for a rating only after something good happens.
- Top beta requests: colleagues' shifts and adding one shift to the phone's calendar (first update), hours worked this month (first update if there's room), a home screen widget (Q2); clock-in in spring; no split shifts or chat for now.
- Crash-free sessions: 99.1% on iOS and 98.4% on Android; half of the Android crashes are a date picker on Samsung phones with Android 12, fixed in a newer library version.
- Accessibility: 40 issues found, 26 fixed; the apps support iOS 16 and Android 9 and up (about 94% of users' phones).
- The app keeps the next 14 days of the rota read-only without signal; marketing says "see your rota even without signal", nothing more.
- Polling every 60 seconds would triple API traffic; refreshing on push brings it to about +40%.
### Launch communication and support
- Managers hear about the app before their staff do; the follow-up email ten days after the launch goes to managers whose staff haven't installed it.
- Support needs training on the release candidate, a daily known-issues list, an escalation path, and agreed answers for schools: nobody has to install the app, and it only sees Bluefin data.
### Team plan billing
- Today seats are set by hand, invoices lack PO numbers, and only the owner sees them; invoices are about a fifth of all support tickets.
- PO numbers, up to three billing contacts, a billing admin role, tax IDs with reverse charge, invoices from the EU company for EU customers, invoices in four languages.
- About 300 teams pay for fewer seats than they use; their bills will go up, and they hear about it before the go-live.
- Dollars and euros only for now; a revenue dashboard for finance comes last, if February goes well.
### What customers say about billing, and Q1 renewals
- Ten recent tickets: paying for people who left, cards declined locking out a whole team, invoices to the wrong person or company, schools that can't pay by card. All but the district invoice are covered by the plan.
- Eight yearly renewals to watch: Hillside Academy Trust (600 seats, January, wants bank transfer, done by hand once more), Oakridge Leisure (240, February, Marc joins), the council's school meals service (190, March, needs the new data agreement), Brightwater Hotels (300, January, adding two hotels), Northgate (80, February), the Savoie ski schools (110, March, seasonal), Lakeside Garden Centres (60, January, locked out once) and Westfield College (450, March, comparing three tools; the app is a must-have).
### Offline mode research
- Why: schools with poor signal in sports halls and basements, outdoor teams (sports clubs, festivals, ski schools), and two competitors that added offline support this year.
- Ten questions: who loses signal and where, what they need to do offline, for how long, conflicts, data on the phone, security, the technical approach, mobile or web, what it means for the API, and how to test it.
- A "what changed since" API would also help the month view and the load from the apps.
- Twelve customers to interview: two secondary schools, a primary school on two sites, two ski schools (Marc joins the French one), a rugby club, two event companies, the ferry cafés, a garden centre, a night cleaning company, and one customer who never mentioned signal, as a control. 45 minutes each, on video.
- Competitors: Rotaworks (offline clock-in), Crewdeck (read-only), Planwise (offline editing, with complaints about lost changes), Stafflane (none), Timeloom (offline swap requests), Tandem Rota (announced).
### Targets
- Mobile: 30% of web staff users also on the app in March, a rating of at least 4.5, crash-free above 99.5%, 20% of managers approving a swap in the app.
- Billing: nobody charged wrongly at the migration (fixed within a day if so), invoice tickets halved compared with November, schools paying by bank transfer without writing in.
- Offline: twelve interviews, a spike on availability, and a recommendation presented in a decision meeting.
### Dependencies and capacity
- Dependencies: Iris for the billing screens (Ade starts from her old designs), Sam for any API work in the first app update, Sam and Lena for the offline spike, finance for what goes on an invoice, legal for the privacy labels, and the release candidate for support's training and articles.
- January: launch week from 4 January, a buffer week after it, billing building from 18 January.
- February: billing code freeze on 5 February, the dry run in the week of 8 February, go-live on 23 February; Anna and Marc are at the schools conference in Birmingham on 9-10 February; Lena is off for the second half of February.
- March was parked during this review and settled at the end of the meeting.
### Risks
- Apple's review (account deletion and Sign in with Apple are in place), Sam as a bottleneck (Ade learns the API side), a wrong charge at the migration (dry run, manual check of large invoices), January support load (a temp, price emails in December), the price change and the launch blurring together (separate emails and weeks), hiring the second mobile engineer, offline research turning into a build, the Android crash rate, and the penetration test in the first week of December.
### Security, school agreements and technical work
- The penetration test (API and both apps) is in the first week of December; serious findings are fixed before submission.
- Three districts want updated data processing agreements; the app sends data only to Bluefin's API, crash reports and analytics, all in the EU.
- Sam's technical list: a new job queue, flaky tests, request logging, the web framework upgrade, realistic staging data (about eight days in all).
### Other business
- Holiday support: two people every working day from 24 December to 1 January; engineering on call: Sam 28-30 December, Lena 31 December and 1 January.
- Marc starts a customer group of eight customers meeting every two months.
- Budget approved for a second mobile engineer (final round) and a backend engineer (role opens in January).
- The board's monthly update in Q1 reports only on the three goals and their targets.
- The Lyon office opens on 1 December; two support people and one salesperson start on 2 December, and the team visits in January.
"""

M4_MY_NOTES = """Q1 = mobile launch / Team billing / offline research.
Iris is the bottleneck: launch > billing screens > website.
Android: decide 1 Dec on crash rate.
Ask Sam to help with the backend job ad."""


# ── the rows ────────────────────────────────────────────────────────────────────
def meetings():
    return [
        dict(local_id="bluefin-1", title="Pricing review", started="2026-11-17 10:00", minutes=42, language="en",
             people=["Anna Petrova", "Marc Dubois"], notes=md(M1_NOTES), my_notes=M1_MY_NOTES,
             transcript=transcript(M1_TRANSCRIPT)),
        dict(local_id="bluefin-2", title="Weekly product sync", started="2026-11-24 09:30", minutes=28, language="en",
             people=["Anna Petrova", "Sam Lee", "Priya Shah"], notes=md(M2_NOTES), my_notes=M2_MY_NOTES,
             transcript=transcript(M2_TRANSCRIPT)),
        dict(local_id="bluefin-3", title="Harbor Bikes onboarding call", started="2026-11-19 15:00", minutes=35,
             language="en", people=["Jordan Ellis", "Anna Petrova"], notes=md(M3_NOTES), my_notes=M3_MY_NOTES,
             transcript=transcript(M3_TRANSCRIPT)),
        dict(local_id="bluefin-4", title="Q1 roadmap planning", started="2026-11-12 14:00", minutes=85, language="en",
             people=["Anna Petrova", "Marc Dubois", "Sam Lee", "Priya Shah"], notes=md(M4_NOTES),
             my_notes=M4_MY_NOTES, transcript=m4_transcript()),
        dict(local_id="bluefin-5", title="1:1 with Sam", started="2026-11-26 16:00", minutes=22, language="en",
             people=["Sam Lee"], notes=md(M5_NOTES), my_notes=M5_MY_NOTES, transcript=transcript(M5_TRANSCRIPT)),
        dict(local_id="bluefin-6", title="Réunion fournisseur", started="2026-11-20 11:00", minutes=30, language="fr",
             people=["Claire Martin"], notes=md(M6_NOTES), my_notes=M6_MY_NOTES, transcript=transcript(M6_TRANSCRIPT)),
    ]


USAGE = {"since": "2026-09-01", "dictations": 120, "dictation_words": 8400, "files": 3, "file_minutes": 95.0}


def usage_stats(rows):
    """The stats object meeting_cloud.usage_stats() writes, with the numbers of the pack (meetings = these six)."""
    return {
        "since": USAGE["since"],
        "meetings": len(rows),
        "meeting_minutes": round(sum(r["minutes"] * 60 for r in rows) / 60.0, 1),
        "dictations": USAGE["dictations"],
        "dictation_words": USAGE["dictation_words"],
        "files": USAGE["files"],
        "file_minutes": USAGE["file_minutes"],
    }


def started_at_utc(local):
    when = datetime.strptime(local, "%Y-%m-%d %H:%M")
    if not (WINTER[0] <= when < WINTER[1]):
        raise ValueError("%s is outside Paris winter time; use zoneinfo for it" % local)
    return when.replace(tzinfo=PARIS_WINTER).astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def content_hash(r):
    """As meeting_cloud.content_hash: sha256 of the row (without the hash) as sorted JSON."""
    body = {
        "local_id": r["local_id"], "title": r["title"], "started_at": started_at_utc(r["started"]),
        "started_local": r["started"], "duration_sec": r["minutes"] * 60, "language": r["language"],
        "people": r["people"], "notes_md": r["notes"], "my_notes": r["my_notes"], "transcript": r["transcript"],
    }
    return hashlib.sha256(json.dumps(body, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()


# ── SQL ─────────────────────────────────────────────────────────────────────────
def q(text):
    """A dollar-quoted literal. Nothing in the data may hold "$q$", nor "$$" (it would end the do block)."""
    if "$q$" in text or "$$" in text or text.startswith("$") or text.endswith("$"):
        raise ValueError("text can't be dollar-quoted safely: %r" % text[:60])
    return "$q$" + text + "$q$"


def sql(rows, stats):
    out = [
        "-- Sample data for the Gusan reviewer account %s (docs/mcp/submission-pack.md, section 3)." % EMAIL,
        "-- GENERATED by make_seed.py: change that file and run it again, never edit this one by hand.",
        "-- Six fictional \"Bluefin\" meetings and one usage row. Writes to the live database: only with the founder's OK.",
        "-- Run as service role (Supabase SQL editor, or the MCP execute_sql tool). Create %s first" % EMAIL,
        "-- (email + password, confirmed). It replaces that account's cloud_meetings and app_usage_stats rows, so it",
        "-- can be run again. One statement, so all of it or nothing.",
        "",
        "do $$",
        "declare",
        "  uid uuid;",
        "begin",
        "  select id into uid from auth.users where lower(email) = '%s';" % EMAIL,
        "  if uid is null then",
        "    raise exception 'create %s first';" % EMAIL,
        "  end if;",
        "",
        "  delete from public.cloud_meetings where user_id = uid;",
        "  delete from public.app_usage_stats where user_id = uid;",
    ]
    for r in rows:
        out += [
            "",
            "  -- %s: %s, %s (local), %d min, transcript %s characters"
            % (r["local_id"], r["title"], r["started"], r["minutes"], format(len(r["transcript"]), ",")),
            "  insert into public.cloud_meetings (user_id, device_id, local_id, title, started_at, started_local,",
            "    duration_sec, language, people, notes_md, my_notes, transcript, content_hash)",
            "  values (",
            "    uid, '%s', '%s', %s," % (DEVICE, r["local_id"], q(r["title"])),
            "    timestamp '%s' at time zone 'Europe/Paris', '%s', %d, '%s',"
            % (r["started"], r["started"], r["minutes"] * 60, r["language"]),
            "    %s::jsonb," % q(json.dumps(r["people"], ensure_ascii=False)),
            "    %s," % q(r["notes"]),
            "    %s," % q(r["my_notes"]),
            "    %s," % q(r["transcript"]),
            "    '%s'" % r["hash"],
            "  );",
        ]
    out += [
        "",
        "  insert into public.app_usage_stats (user_id, device_id, stats, updated_at)",
        "  values (uid, '%s', %s::jsonb, now());" % (DEVICE, q(json.dumps(stats, ensure_ascii=False))),
        "",
        "  raise notice 'Seeded % meetings for %', (select count(*) from public.cloud_meetings where user_id = uid), '"
        + EMAIL + "';",
        "end $$;",
        "",
        "-- What is there now:",
        "select local_id, title, started_local, duration_sec / 60 as minutes, length(transcript) as transcript_chars",
        "from public.cloud_meetings",
        "where user_id = (select id from auth.users where lower(email) = '%s')" % EMAIL,
        "order by started_at desc;",
        "",
    ]
    return "\n".join(out)


# ── checks ──────────────────────────────────────────────────────────────────────
def words(r):
    """Roughly the words the generated `search` column holds ('simple' config: lowercased, no stemming)."""
    text = " ".join([r["title"], " ".join(r["people"]), r["notes"], r["my_notes"], r["transcript"]])
    return set(re.findall(r"\w+", text.lower()))


def search(rows, query):
    """The meetings cloud_meetings_search finds with every word of the query (each word as a prefix)."""
    terms = re.findall(r"\w+", query.lower())
    return [r["local_id"] for r in rows if all(any(w.startswith(t) for w in words(r)) for t in terms)]


def check(rows, stats):
    problems = []

    def need(ok, what):
        if not ok:
            problems.append(what)

    by = {r["local_id"]: r for r in rows}
    for r in rows:
        need(1 <= len(r["local_id"]) <= 100 and 1 <= len(DEVICE) <= 100, "%s: id length" % r["local_id"])
        need(len(r["title"]) <= 500, "%s: title too long" % r["local_id"])
        need(len(r["started"]) <= 40 and len(r["language"]) <= 40, "%s: started_local/language" % r["local_id"])
        need(len(json.dumps(r["people"]).encode("utf-8")) < 20000, "%s: people too big" % r["local_id"])
        need(len(r["notes"]) <= 400000, "%s: notes too long" % r["local_id"])
        need(len(r["my_notes"]) <= 200000, "%s: my_notes too long" % r["local_id"])
        need(len(r["transcript"].encode("utf-8")) <= 2900000, "%s: transcript too big" % r["local_id"])
        need(len(r["hash"]) <= 128, "%s: hash" % r["local_id"])
        for name in ("title", "notes", "my_notes", "transcript"):
            need("$q$" not in r[name] and "$$" not in r[name], "%s: %s has a dollar quote" % (r["local_id"], name))
        need("You: " in r["transcript"], "%s: the reviewer never speaks" % r["local_id"])
        for who in r["people"]:
            need("\n\n%s: " % who in "\n\n" + r["transcript"], "%s: %s never speaks" % (r["local_id"], who))
    need(len(rows) <= 20000, "row cap")
    need(stats["meeting_minutes"] == 242 and stats["meetings"] == 6, "usage: 6 meetings, 242 minutes")

    m1, m2, m4 = by["bluefin-1"], by["bluefin-2"], by["bluefin-4"]
    need("\n\nMarc Dubois: If we drop the annual discount below 20%, we lose the schools." in "\n\n" + m1["transcript"],
         "M1: Marc's line")
    need("If we drop the annual discount below 20%" not in m1["notes"], "M1: the quote must come from the transcript")
    need("Ask finance about EU VAT on seats." == m1["my_notes"], "M1: typed notes")
    for fact in ("from $12 to $15 a seat", "from 1 January", "stays at 20%", "(Owner: Marc Dubois, Due: 24 November)",
                 "(Owner: Anna Petrova, Due: 1 December)"):
        need(fact in m1["notes"], "M1 notes: %s" % fact)
    for fact in ("moves from 7 January to 15 January", "Fix the login bug", "(Owner: Sam Lee, Due: 28 November)",
                 "Write the release notes", "Book the call with the most active beta testers, early December (Owner: You)"):
        need(fact in m2["notes"], "M2 notes: %s" % fact)
    need(m2["notes"].count("(Owner: You") == 1, "M2: the reviewer has exactly one action item")
    need(len(m4["transcript"]) > 60000, "M4: transcript over 60,000 characters")
    paras = m4["transcript"].split("\n\n")
    need(paras.count(CHECKABLE_LINE) == 1, "M4: the checkable line, once, as its own paragraph")
    need(m4["transcript"].count("two weeks") == 1, "M4: 'two weeks' only in the checkable line")
    need(m4["transcript"].find(CHECKABLE_LINE) > 0.98 * len(m4["transcript"]), "M4: the checkable line near the end")
    need("two weeks" not in m4["notes"] and "second half of March" not in m4["notes"], "M4: notes keep the end out")
    need(by["bluefin-6"]["language"] == "fr", "M6: French")

    # what the search finds for the test prompts' likely queries (every word, as a prefix)
    expect = {
        "pricing review": ["bluefin-1"], "pricing": ["bluefin-1"], "Marc annual discount": ["bluefin-1"],
        "annual discount": ["bluefin-1"], "weekly product sync": ["bluefin-2"], "Harbor Bikes": ["bluefin-3"],
        "livraison": ["bluefin-6"],
    }
    for query, ids in expect.items():
        found = search(rows, query)
        need(found == ids, "search %r finds %s, expected %s" % (query, found, ids))
    for name in ("weekly", "discount", "pricing"):
        need(name not in m4["transcript"].lower() and name not in m4["notes"].lower(), "M4 has %r" % name)
    return problems


def main():
    rows = meetings()
    for r in rows:
        r["hash"] = content_hash(r)
    stats = usage_stats(rows)
    text = sql(rows, stats)
    problems = check(rows, stats)
    body = text[text.index("do $$"):text.index("end $$;") + len("end $$;")]
    if body.count("$$") != 2:
        problems.append("the do block holds another $$")
    if text.count("$q$") % 2:
        problems.append("unbalanced $q$")
    for r in rows:
        print("%-10s %-30s %-17s %3d min  transcript %6s chars  notes %5s chars"
              % (r["local_id"], r["title"], r["started"], r["minutes"], format(len(r["transcript"]), ","),
                 format(len(r["notes"]), ",")))
    print("usage:", json.dumps(stats))
    for query in ("pricing review", "Marc annual discount", "weekly product sync", "product sync", "Q1 roadmap",
                  "offline mode", "login bug", "Harbor Bikes", "livraison", "Sam"):
        print("search %-22r -> %s" % (query, ", ".join(search(rows, query)) or "-"))
    if problems:
        print("\nPROBLEMS:\n- " + "\n- ".join(problems))
        return 1
    OUT.write_text(text, encoding="utf-8", newline="\n")
    print("\nwrote %s (%s characters)" % (OUT, format(len(text), ",")))
    return 0


if __name__ == "__main__":
    sys.exit(main())
