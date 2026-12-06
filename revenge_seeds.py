"""Revenge-specific writing rules and random story seeds.

Why this exists: the library filled with one template, "the boss orders the narrator to do something wrong, the
narrator complies in a way that backfires on the boss, a higher boss fires them". It is slow (the setup is a
procedural dilemma), the narrator is passive and complicit, the payoff is small and happens off-screen.

What works is the same three ingredients in any setting: an antagonist the viewer cannot stand, an injustice that
makes their blood boil, and a payback that the antagonist's own pride, words or choices cause, on screen, leaving
the narrator clearly ahead. The best proven version is "the undervalued asset" at work (fired for being overpaid,
the business falls apart, the narrator is rehired for double), but the same shape runs in families, neighbours,
customers, friends and money, so seeds pick an arena first. Seeds are chosen in code so a batch cannot collapse
into one template.
"""
import random

# WORK arena. The engine of each story: an injustice that is clear in one sentence, and a payoff that comes from the
# narrator's real value being missed. Every one ends with the narrator clearly better off.
ENGINES = [
    "the owner goes on holiday and leaves their entitled son or daughter in charge for a week, who 'optimises' by firing the narrator for being overpaid, and the clients and deals the narrator quietly held together start leaving",
    "the owner's entitled son or daughter takes over, fires the narrator for being 'overpaid', and the clients and deals the narrator quietly held together start leaving",
    "a new manager cuts the narrator's role as 'redundant' and only then learns that every difficult client asks for the narrator by name",
    "the narrator's idea or system is credited to someone else, and when that person is made to run it alone it falls apart in public",
    "the narrator is passed over for a promotion that goes to the boss's relative, then asked to train them, and trains them thoroughly, honestly, in exactly what the job is",
    "the narrator is laid off the week before the biggest contract renewal, and the client refuses to sign with anyone else",
    "the narrator is forced out of the company they helped build, and starts a competitor that takes the clients one by one because the clients followed the narrator",
    "the narrator is blamed for a failure that was the boss's decision, and the paper trail the narrator kept all along comes out at the worst possible moment",
    "a team lead takes credit in front of the board, then is asked a follow-up question only the narrator could answer, with the narrator sitting right there",
    "the narrator's contract is cut to save money, a rival offers the narrator a better one, and the old employer loses the account the same week",
    "the narrator is dismissed over an unfair rule (a dress code, a title, a seniority line), and the person who dismissed them is then the one who has to explain the loss to the people who matter",
    "a landlord, client or customer who treats the narrator as disposable discovers, publicly, that the narrator was the only reason it worked",
    "the owner is in hospital for a week, the narrator is told to report to the owner's inexperienced child, and is fired for questioning a change that the narrator knows will cause a shutdown",
    "the narrator is fired by text message the morning before a trade show, because they were 'too expensive to send', and the booth, the demo and the contacts all depended on them",
    "a merger brings in a consultant who scores everyone by 'output per hour' and cuts the narrator, whose work is the reason other people's output looks good",
    "the narrator is told to hand over their notes and leave immediately, so the new owner has no idea where anything is, the keys, the logins or the supplier terms",
    "a branch manager is 'restructured' away, and the three branches that the narrator quietly coached lose their best people within a month",
    "the narrator is told their long-standing discount deal with a supplier is 'unprofessional' and ended, and the supplier stops answering the phone to anyone but the narrator",
    "a family firm's heir moves production to a cheaper vendor against the narrator's warning, and the first order comes back wrong in front of the biggest customer",
    "the narrator is told to take a pay cut or leave, takes the offer to leave, and the rest of the team follows them within the quarter",
    "a new owner scraps the narrator's overtime and on-call arrangement as 'waste', and the first emergency happens at 2 a.m. with nobody answering",
    "the narrator is publicly blamed in a staff meeting for something the new boss approved, and has the email thread with the approval",
    "the narrator's long-time client is told 'we are changing your account manager', and the client quietly asks the narrator to call them from a personal number",
    "the narrator is asked to train their cheaper replacement, does exactly what was asked, and the replacement is left with only what is in the written handbook",
    "a software or process overhaul is forced through over the narrator's objections, and its first live day is the day the narrator is no longer there to fix it",
    "the narrator gives notice calmly after being talked down to, and the notice period turns out to be the only time the place ran properly",
    "the owner's golden child gets the narrator's key account, and the account's owner asks why they keep getting the wrong answers",
]

# What the narrator is really good at: the specific, unglamorous thing that nobody noticed was holding it up.
HIDDEN_VALUES = [
    "the person who quietly fixes the problems before anyone upstairs hears about them",
    "the one everyone in the building calls when the system breaks",
    "the person the suppliers, drivers or contractors trust, because they always pay and always answer the phone",
    "the only person who can read the old records, the old machines or the old contract terms",
    "the one who holds the long relationships with the three biggest customers",
    "the person who does the work of two roles for the pay of one",
    "the person who trained everyone else and never wrote any of it down for them",
    "the one who keeps the regulators, inspectors or auditors calm",
    "the one who knows which customers pay late, which pay early, and which will leave over a single missed call",
    "the only person who knows where the real stock is, against what the system says",
    "the one who talks the angry customers down and sends them back as repeat buyers",
    "the only person with a working relationship with the local council, inspector or landlord",
    "the one who has fixed the same machine for eleven years with parts nobody sells any more",
    "the person who writes the quotes, and the only one who knows what a job really costs",
    "the one who remembers every regular's order, name and family",
    "the person who covers every sick day, holiday and no-show without being asked",
    "the one who built the supplier network from nothing, one phone call at a time",
    "the person who knows which rules are real and which are just habit, and quietly keeps the place legal",
    "the only one who can calm the owner's worst customer",
    "the person who has trained the last six hires, all of whom now report to someone else",
]

# The antagonist: they must be punishable by their own decision, not by a trick. Specific and quotable.
ANTAGONISTS = [
    "the owner's son, a business-school graduate, left in charge for a week while his father is on holiday, who arrives with a slide deck about 'lean operations' and a list of people to cut",
    "the owner's daughter, handed a title she did not earn, who tells the people who run the place that she knows better than her own father and 'fresh eyes see waste'",
    "a founder's nephew on a one-week 'shadowing' stint who treats it as a takeover, says 'streamline', 'optimise' and 'low-hanging fruit' in every sentence, and has never done a single shift",
    "a new director brought in to 'modernise', who is sure a quiet department means an unneeded one and refuses to look at the numbers behind it",
    "the owner's heir, back from an MBA, who calls decades of hard-won know-how 'legacy thinking' and cuts the most experienced, best-paid person first to prove a point",
    "a smug assistant manager, promoted a month ago, who announces 'nobody is irreplaceable' to the whole team and means it",
    "a founder's relative with a printed cost-savings spreadsheet, who tells the narrator their salary 'doesn't make sense for what you do'",
    "a boss's golden child who takes credit in front of the board, then makes a decision against every warning the narrator gave",
    "the owner's son-in-law, who has been promoted over a dozen people and treats a clipboard as a sceptre",
    "a private-equity associate with a laptop and a spreadsheet, who has spent exactly one afternoon on the shop floor",
    "a consultant who bills by the hour and calls the narrator's role 'a headcount line'",
    "the owner's twenty-something grandchild, home from university, who is 'just helping out' and has opinions about all of it",
    "a new operations manager who has memorised every efficiency term and not one customer's name",
    "a head office rep who visits once a quarter and rewrites the rules on the way out",
    "the owner's second wife's nephew, hired as 'strategy lead' with no responsibilities he will admit to",
    "an interim manager who is paid for cuts and is judged on how many he makes",
]

# The antagonist's personality is shown, not told: these are the behaviours that make a viewer dislike them.
ANTAGONIST_TRAITS = [
    "arrogant and loud about it, sure the experts are wrong and that they know the business better than the people who built it",
    "entitled: expects respect and results for a title, and is visibly bored by the actual work",
    "bratty and petty: dismisses concerns with a smirk, rolls their eyes, and never lets a correction go",
    "obsessed with buzzwords ('optimise', 'cut costs', 'lean', 'synergy') and uses them instead of answers",
    "ignores every warning and takes the warning as a personal insult",
    "name-drops a parent, a degree or a course and treats the staff like children",
    "never says sorry, and re-words every mistake into somebody else's",
    "takes credit loudly and passes blame quietly",
    "talks over the narrator and finishes their sentences wrongly",
    "treats an hour spent on a real problem as an hour wasted",
    "always 'busy', never available when anything actually goes wrong",
    "compares everything to a famous company they once read a case study about",
    "is nicer to customers who can hurt them and cruel to those who cannot",
    "thinks having a rule written down means the problem is fixed",
]

# Settings that are concrete and not the same office in every video. No glamour required.
SETTINGS = [
    "a family-owned logistics and freight company",
    "a mid-size accounting and payroll firm",
    "a regional plumbing and heating contractor",
    "a small software and IT-support company",
    "a restaurant group with three locations",
    "a catering and events business",
    "a design and print studio",
    "a regional medical billing office",
    "a wholesale food or drinks distributor",
    "a marketing agency with five big clients",
    "a farm supply and equipment dealer",
    "a boutique recruiting firm",
    "a property management company",
    "a manufacturing plant that makes one specific part",
    "a local news and advertising outlet",
    "an engineering and surveying practice",
    "a bakery and wholesale pastry business",
    "a vet clinic and boarding kennel",
    "a family-run hardware store with a contractor trade desk",
    "a private dental or physio practice",
    "a regional courier and last-mile delivery firm",
    "a hotel with a conference and wedding trade",
    "a commercial cleaning and facilities company",
    "a brewery and taproom",
    "a charter airline's ground-handling operation",
    "a printing and signage shop with a few large corporate accounts",
    "a landscaping and tree-surgery company",
    "a car dealership with a service department",
    "a conveyancing law office",
    "a family-owned supermarket",
    "an events and AV-hire company",
    "a call centre and customer-support operation",
    "a school-uniform wholesaler",
    "a boat yard and marina",
]

# How the narrator ends. Always better off, in a way that can be pictured. This is the satisfying half.
PAYOFFS = [
    "the old employer comes back with an offer for twice the pay, and the narrator names terms that are not only about money",
    "the narrator turns it down, and the old employer is shown, calmly, what they lost and where it went",
    "the narrator's new venture wins the biggest client, and the old employer hears about it from that client",
    "the narrator accepts the job back as a partner, with the person who fired them reporting to someone else",
    "the narrator is rehired at double the salary, and the first thing they do is fix the one thing that caused all of it",
    "the narrator's own company overtakes the old one within a year, and the closing detail is a small, specific, quiet one",
    "the old company offers the narrator a consulting fee at the hourly rate the narrator first asked for, plus the extra",
    "the narrator is called back during a live crisis and quotes a day rate, in cash, before touching it",
    "the biggest client announces they are moving their business, and names the narrator's new company in the email",
    "the narrator is offered the antagonist's old title, with the antagonist's old office, and says yes to the title only",
    "the owner personally calls the narrator, apologises in one sentence and asks what it will take, and the narrator tells them",
    "the narrator buys a stake in the business that the antagonist was supposed to inherit",
    "the narrator's former colleagues quit together and join the new venture, and the old firm's phone stops ringing",
    "the narrator signs the biggest contract of their career on the same date the old firm lost it",
    "the narrator is hired by the old firm's competitor at higher pay, and the first project is for the old firm's top client",
    "the narrator returns on a six-month contract at triple the rate, and one clause requires the antagonist not to be in the room",
    "the narrator is asked to name their price by the person who fired them, and the closing detail is the exact figure",
]

# How it is told. Varied so every video is not one deadpan register.
FORMS = [
    "a story told to a friend over a drink, with the odd aside",
    "a calm, slightly smug first-person account, never gloating",
    "a story told mostly through what people said, with little narration",
    "a story told to someone about to make the same mistake the antagonist made, as a warning",
    "a story told in order, one short dated step at a time, as it unravelled",
    "a plain first-person account that starts at the call and goes back to explain how it came to that",
    "a story told to a younger relative, with the odd bit of advice",
    "a dry, understated account that lets the numbers do the work",
]

# ---------------------------------------------------------------- other arenas
# The lists above are the WORK arena. Every arena has the same shape: an injustice that makes a viewer's blood
# boil, an antagonist the viewer cannot stand, something the narrator has that the antagonist ignores, and a
# payback that comes from the antagonist's own words or choices.
FAMILY = {
    "engines": [
        "at a family dinner, an insufferable relative mocks the narrator's job, home or partner, and then asks the narrator for a large favour in the same breath",
        "a golden-child sibling takes credit for something the narrator did for the family, and the family thanks the sibling in front of the narrator",
        "a mother-in-law announces the narrator is 'not family' and bars them from a gathering, then discovers who owns the place, who paid, or who holds the key",
        "a parent or grandparent publicly says the narrator 'never amounted to anything', at the exact event the narrator is quietly the guest of honour",
        "a sibling demands the narrator's savings, room or inheritance 'because you don't have kids', and has it announced as already decided",
        "the narrator is excluded from a family trip, wedding party or photo, and the thing everyone is celebrating turns out to depend on the narrator",
        "a relative spends a holiday insulting the narrator's cooking, cleaning and parenting, in the narrator's own home, with a running commentary",
        "an uncle or aunt boasts at a reunion about a successful business, and the narrator, who has a specific, true, unglamorous fact about it, says it calmly in front of everyone",
        "a family member spreads a flattering lie about themselves at a big gathering, and the narrator has the receipts and the patience",
        "the narrator is told 'family helps family' by a relative who has never once helped, and takes them at their word, to the letter",
        "a stepparent or step-sibling treats the narrator as a guest in their own childhood home and sets a rule, which the narrator then follows exactly",
        "a sibling's spouse corrects the narrator in front of everyone on something the narrator is a real expert in, and keeps going",
    ],
    "antagonists": [
        "an aunt who ranks everyone's life out loud and has opinions about the narrator's weight, job and car",
        "a brother-in-law who calls himself 'the only one who actually works' and has not paid a bill in a year",
        "a mother-in-law who 'only wants what's best' and keeps a list of the narrator's failings",
        "a golden-child older sibling who has never been told no",
        "a know-it-all cousin who brings a laminated plan to every family event",
        "a grandmother who loudly compares the grandchildren, and always names the narrator last",
        "a step-parent who is polite in public and a different person in the kitchen",
        "a sister-in-law who treats other people's homes as hers and other people's time as a service",
    ],
    "edges": [
        "the one who actually pays, hosts and arranges, and nobody has noticed",
        "the one who knows a specific, true thing that would end the antagonist's story in one sentence",
        "the one the whole family quietly relies on for the thing nobody wants to do",
        "the one who holds the keys, the deed, the account or the booking",
        "the one who has kept every message, receipt and promise, and is very calm about it",
        "the one the children, pets or elders only trust",
    ],
    "settings": [
        "a family Christmas or holiday dinner", "a wedding weekend", "a funeral reception",
        "a big birthday party", "a shared family holiday house", "a reunion at a rented hall",
        "a baby shower or christening", "the narrator's own home, with unwanted house guests",
    ],
    "payoffs": [
        "the antagonist is shown up in front of the whole room, in their own words, and the room goes quiet",
        "the narrator calmly reads out the thing everyone has been avoiding, and the antagonist leaves",
        "the antagonist is asked to pay what they have been calling 'a small favour' for years, in writing",
        "the family sides with the narrator, in the most awkward way possible, and the antagonist is not invited next year",
        "the antagonist has to ask the narrator for help in front of the people they mocked them in front of, and the narrator says yes on one condition",
        "the favourite is revealed not to have done what they were thanked for, and the thank-you speech is corrected live",
    ],
}

NEIGHBOURS = {
    "engines": [
        "a neighbour reports the narrator for a made-up rule violation, and the real rules, applied evenly, apply first to the neighbour",
        "a landlord keeps the narrator's deposit over a fake damage claim, and the narrator has every dated photo",
        "an HOA board member fines the narrator for a harmless thing and then breaks the rule they cited, in front of the whole street",
        "a neighbour parks across the narrator's drive, calls it 'public road', and then needs the narrator's help urgently",
        "a landlord raises rent, threatens eviction and cuts services, then needs the narrator for something only a tenant can do",
        "a neighbour builds against the property line, calls the narrator petty for asking, and the survey says exactly where the line is",
        "a neighbour posts a smug sign about 'respect' and then ignores every rule on it, one by one, on camera",
        "a landlord enters the narrator's flat without notice, tells them it is allowed, and the lease says what it says",
        "a building manager tells the narrator the shared amenity is 'residents only' and then needs to prove who a resident is",
        "a neighbour demands the narrator remove a tree, fence or flag, and then finds out who legally owns what",
    ],
    "antagonists": [
        "a self-appointed street 'safety officer' with a clipboard and a megaphone voice",
        "a landlord who is 'family-run' and has never said sorry in his life",
        "an HOA chair who quotes the rulebook and has not read the second half",
        "a neighbour who 'knows the bylaws' and has made a hobby of other people's lawns",
        "a property manager who answers every request with 'that's not my department'",
        "a retired know-it-all who is sure he was a lawyer",
    ],
    "edges": [
        "the one who has read the lease, covenant or bylaw, and kept a dated record",
        "the one who has a photo, a timestamp and a calm voice",
        "the one the other neighbours quietly trust and call first",
        "the one who owns the thing the antagonist is standing on",
    ],
    "settings": [
        "a terraced street", "a gated community with a very busy HOA", "a small apartment block",
        "a cul-de-sac of identical houses", "a rented flat above a shop", "a village with a parish council",
    ],
    "payoffs": [
        "the antagonist is publicly shown to have done the very thing they punished others for, in front of the same neighbours, and loses the role they used it to hold",
        "the landlord returns the deposit with interest, and a written apology, and the narrator is offered the building next door",
        "the board quietly removes the antagonist after the vote, and the narrator is asked to stand",
        "the survey, the lease or the bylaw is read aloud, and the antagonist has to move their own fence, car or sign",
    ],
}

CUSTOMER = {
    "engines": [
        "an entitled customer berates the narrator over a policy, demands a manager, and is told the narrator is the owner",
        "a customer 'knows the owner' and demands favours, and the narrator quietly does exactly what the owner would do",
        "a rude client brags that they can 'get anyone fired', and the narrator's boss is standing right behind them",
        "a customer insults the narrator in front of a queue, and the next person in the queue is the one the customer needs",
        "a passenger or diner demands an upgrade or discount by threatening a bad review, and the narrator tells them the exact, true policy",
        "a customer accuses the narrator of stealing, and the cameras, the receipts and the staff all say otherwise",
        "a client refuses to pay the invoice and then needs the narrator's work back urgently, and the contract says who owns what",
        "a self-important guest breaks the rules of the place and says 'do you know who I am', and the narrator does, politely",
    ],
    "antagonists": [
        "a customer who is never wrong and has a long list of previous victories",
        "a 'VIP' who needs the staff to know they are a VIP",
        "a client who treats every invoice as an opening offer",
        "a regular who treats the narrator as a personal servant",
        "a self-declared expert who has watched one video about the narrator's whole trade",
    ],
    "edges": [
        "the one who knows the exact policy, the price, the log and the camera angle",
        "the one who is secretly the owner, manager or the customer's own client",
        "the one with the paperwork",
        "the one everyone else in the room is quietly cheering for",
    ],
    "settings": [
        "a busy restaurant", "an airport check-in desk", "a freelance design project", "a hotel front desk",
        "a hardware-store trade counter", "a salon", "a small bank branch", "a repair shop",
    ],
    "payoffs": [
        "the customer's own words, in front of the room, are read back to them, and they leave without the thing they came for",
        "the customer finds out who the narrator is, and it is exactly the person they were trying to impress",
        "the client pays in full plus the late fee, and the narrator signs one more contract, on the narrator's terms",
        "the customer keeps escalating in front of a full room until they are asked to leave, and the person they tried to get fired is thanked",
    ],
}

SOCIAL = {
    "engines": [
        "a friend or bridesmaid makes a power play at the narrator's wedding or party, and the thing they were hiding is quietly shown to the room",
        "a friend group excludes the narrator and then needs the narrator for the one thing nobody else can do",
        "a group-project partner takes credit, and the lecturer, boss or judge asks a follow-up question only the narrator can answer",
        "a school parent or PTA queen publicly shames the narrator's kid or the narrator, and their own record is the next item on the agenda",
        "an ex 'wins' the break-up, tells everyone a story about the narrator, and the story is easy to check",
        "a friend borrows money, a car or a place to stay, refuses to return it, and is introduced to the narrator's new boss, partner or landlord",
        "a competitive coworker or teammate sabotages the narrator's entry in a contest, and the entry's own result is read aloud",
        "a clique leader sets a dress code, ranking or rule for everyone else, and then breaks it publicly",
    ],
    "antagonists": [
        "a bridesmaid who makes the wedding about herself and thinks it is her right",
        "a PTA chair who runs it like a small kingdom",
        "a friend who is 'brutally honest' about everyone but themselves",
        "a team captain who is sure the team is nothing without them",
        "an ex who curated the version of events and has not rechecked it",
        "a social-media cousin who films everything for the audience",
    ],
    "edges": [
        "the one whose quiet competence everyone else's plans lean on",
        "the one who has the message thread, the schedule and the contract",
        "the one who let the antagonist have a rope's length of rope",
        "the one the group will go quiet for the moment they speak",
    ],
    "settings": [
        "a wedding", "a school fundraiser", "a friend group's group chat", "a student society",
        "an amateur sports team", "a charity committee", "a book club that is not about books",
    ],
    "payoffs": [
        "the antagonist is shown, in their own words and handwriting, to be exactly what they accused the narrator of being",
        "the group quietly moves on without the antagonist, and the narrator is asked to run what they ran",
        "the result is read out in public, and the person they tried to sink is first on the list",
        "the thing they hid is revealed in the most polite way possible, with no need for the narrator to raise their voice",
    ],
}

MONEY = {
    "engines": [
        "a relative or friend demands the narrator's help 'because you owe me', and the narrator finds the one thing they actually owe, and pays it, exactly",
        "an inheritance, will or trust is read, the antagonist assumes they are owed everything, and the narrator is the executor",
        "the narrator's work is taken for free 'for exposure', and the person who took it needs it fixed for a deadline",
        "a landlord, buyer or seller tries to cut the narrator out of a deal and brags about it, and the people who needed the narrator walk away from the deal",
        "a business partner pushes the narrator out and takes the credit, and the clients and staff who knew who did the work follow the narrator",
        "a person who 'invested' in the narrator's idea claims ownership in public, and the people who watched the narrator build it back the narrator instead",
        "a charity or group collects money, the treasurer treats it as their own, and the narrator, as the volunteer who actually kept the books, is asked for the records",
    ],
    "antagonists": [
        "a smug 'investor' who says 'I made you' about work he has never read",
        "an uncle who has been borrowing for twenty years and calls it 'family'",
        "a cousin who has already spent the inheritance in their head",
        "a business partner who is always 'the face of the company'",
        "a self-made man who tells everyone he is self-made and has never mentioned the loan from the narrator",
    ],
    "edges": [
        "the one who has the signed copy, the dated email and the original",
        "the one the bank, solicitor or accountant actually calls",
        "the one who has been quietly keeping the whole thing solvent",
    ],
    "settings": [
        "a solicitor's office", "a family business meeting", "a shared bank account", "a start-up that was supposed to be a partnership",
        "a house sale", "a charity treasurer's report",
    ],
    "payoffs": [
        "the antagonist is handed a full, itemised, correct statement, and the number at the bottom is the one that matters",
        "the document is read aloud, the antagonist's face is described in one dry sentence, and the narrator is paid in full",
        "the narrator ends up with the thing the antagonist was sure was theirs, by the exact terms the antagonist signed",
        "the antagonist repeats their claim in front of witnesses and loses the thing they bragged about owning",
    ],
}

# Each arena: (weight, data). Work stays the most common because it is the proven engine, but is never the only one.
ARENAS = {
    "work": (3, {"engines": ENGINES, "antagonists": ANTAGONISTS, "edges": HIDDEN_VALUES,
                 "settings": SETTINGS, "payoffs": PAYOFFS}),
    "family": (3, FAMILY),
    "neighbours and landlords": (2, NEIGHBOURS),
    "customers and clients": (2, CUSTOMER),
    "friends, school and weddings": (2, SOCIAL),
    "money and inheritance": (1, MONEY),
}


# Premise shapes the saved library is already saturated with. Banned for new revenge premises.
BANNED = (
    "- the narrator is ordered or pressured to falsify, hide, delete, backdate, mislabel, overcharge or lie "
    "(books, invoices, reports, records, labels, quality, inspections, paperwork)\n"
    "- the narrator 'maliciously complies' by doing it under the boss's own name or login so the boss's boss "
    "sees it\n"
    "- the whole story is a procedural trap: a loophole, a clause, a form or a policy that is turned against someone, "
    "with no human antagonist the viewer can't stand\n"
    "- the narrator is a junior, freelancer, intern, receptionist or part-timer whose only power is paperwork\n"
    "- a villain whose misdeed is cheating customers, a donor, a museum or an inspector\n"
    "- any premise where the narrator starts by agreeing to do something they know is wrong\n"
    "- the win is a document, letter, statement or record read aloud, with the antagonist losing only a few minutes "
    "of face (a taxi home, a missing photo)\n"
    "- the narrator arrives at the confrontation carrying prepared evidence in an envelope, or has kept a "
    "secret for years with no believable reason\n"
    "- a payoff that is a technicality: a clause, policy, bylaw, fee or page of a contract read out ('well, "
    "actually...') instead of the antagonist's own behaviour costing them something real\n"
    "- an antagonist whose offence only inconveniences the narrator, with no sympathetic person hurt in front "
    "of witnesses\n"
    "- a premise that is only a workplace story: other settings (family, neighbours, customers, friends, "
    "weddings, money) are just as valuable"
)


def seed_lines(n, rng=random):
    """n numbered constraints. Each draws an arena, then an engine, antagonist, trait, edge, setting and payoff from it."""
    def pick(options, k):
        pool = list(options)
        rng.shuffle(pool)
        while len(pool) < k:  # more premises than options: reuse, but only after every option has been used
            extra = list(options)
            rng.shuffle(extra)
            pool += extra
        return pool[:k]
    names = list(ARENAS)
    chosen = rng.choices(names, weights=[ARENAS[a][0] for a in names], k=n)
    # Within one batch each arena's lists are shuffled so two premises from the same arena do not repeat an item.
    pools = {a: {key: pick(ARENAS[a][1][key], chosen.count(a)) for key in ARENAS[a][1]} for a in set(chosen)}
    traits = pick(ANTAGONIST_TRAITS, n)
    out = []
    for i, arena in enumerate(chosen):
        d = pools[arena]
        out.append(
            f"{i + 1}. Arena: {arena}. Engine: {d['engines'].pop()}. Antagonist: {d['antagonists'].pop()}, "
            f"{traits[i]}. The narrator's edge: {d['edges'].pop()}. Setting: {d['settings'].pop()}. "
            f"Ending: {d['payoffs'].pop()}. Told as: {rng.choice(FORMS)}.")
    return "\n".join(out)


CRAFT = """- This is a satisfying comeuppance story. It needs three things, and each must be strong: an antagonist the
  viewer cannot stand, an injustice that makes their blood boil, and a payback that is earned and visible.
  A neat plot with a faceless villain or a mild wrong is not enough.
- The antagonist is established in the first third, before they cause any harm, so the audience dislikes them
  first. Show them, never describe them: a specific entrance, a quoted line that is arrogant, entitled,
  dismissive or insufferable, a habit that makes everyone wince, and an utter certainty that they are right.
  It could be a boss, a relative, a landlord, a customer, a friend. Give each of those traits a line of dialogue
  or an action. In a work story a buzzword speech ('optimise', 'cut costs', 'lean') or ignoring the experienced
  person's warning does this; in a family story it is the running commentary and the insult at the table.
- The injustice must be clear in one sentence a stranger would repeat, and unfair enough that the viewer
  wants to see it answered: fired for being 'too expensive', insulted at the narrator's own table, locked out
  of a family event, accused of something they did not do. Show the antagonist saying it, with a direct,
  quotable line, in front of other people. Let the narrator feel it, briefly and honestly, without wallowing.
- The outrage test: the injustice must land on a specific, sympathetic person (often not only the narrator: a
  colleague of twenty-six years, a carer, a grieving widow, a child) in front of witnesses, and the antagonist
  must be gratuitously cruel or smug about it. A rude demand that only inconveniences the narrator is not enough.
- No pedantic payoffs. A clause, policy, rule or technicality may be a supporting detail but is never the win:
  'well, actually, the policy says...' is not satisfying. The win comes from the antagonist's own escalating
  behaviour, which costs them something they would miss (a client, a sponsor, a position, a house, their name in
  front of the people they wanted to impress), while the narrator or the wronged person ends clearly ahead.
  Let the antagonist dig the hole by repeating, doubling down or boasting; the narrator only stays calm.
- A document, record or statement may confirm the win but is never the win. The antagonist must lose something
  concrete and personal that they would miss: money, a position, a seat, a gift they had already promised to
  other people, a deal, or their standing with the people they were performing for. Best of all, their own
  boast or promise to an audience becomes the thing that costs them: they announce, promise or sell what is not
  theirs, and have to face the people they told. Let them double down twice before the reveal so the viewer feels
  the trap closing, without the narrator springing it.
- The narrator does not stage an ambush. No hidden evidence prepared for the occasion: they answer what is
  said to them, with something they would naturally have with them, or something that arrives on its own. If the
  narrator kept a fact quiet, give a believable reason (they were never asked, they were grieving, they had no
  reason to argue) and keep it modest.
- Keep the cast small and the relationships clear to someone who is only listening. At most four named people in
  the main scene. State each relationship once, in plain words ('my husband's mother', 'my sister', 'the
  groom's father'), and do not mix words for the same person. Use names that sound clearly different, and a role
  for anyone minor.
- Official institutions behave realistically: a bank states balances and payoffs, a registry records ownership,
  a solicitor drafts and reads wills. Do not have an institution say something outside its job.
- The narrator ends clearly ahead, not only the person they helped. A kind gesture at the end is fine, but the
  narrator's own position, money, role or standing must visibly improve first.
- Use at most one coincidence (a relative in the right job, a witness in the right room) and plant it early.
- It must hang together. Before writing, decide privately the cause chain: what the narrator holds, what the
  antagonist does about it, and why each step makes the next one happen. Every failure must have a reason a
  listener can see: if the thing the narrator left behind could have prevented a problem, say what stopped
  anyone using it (the antagonist forbade it, deleted it, ignored it, or did not know it existed).
- Plant and pay off. Every named person, object, event or number is used later or cut: no stray plants (a 'signing'
  or a 'binder' that never matters). The ending must use something established in the first half, and no key
  fact may first appear in the last third.
- Keep the physical and numeric facts consistent. An object is in one place at a time and gets to the next scene
  in a way the listener can follow. Numbers must add up: a saving, a salary, a contract value, a count of days. Pick
  a few figures, keep them simple, and reuse them.
- The narrator is present for the key scenes, or hears them live (a call, a voicemail, a message in the moment).
  Do not report the main unravelling secondhand ('a former colleague told me the rest'): put the narrator on the
  phone, in the room, or reading the message as it arrives.
- The antagonist must face the narrator, or the consequence, in scene and say something that damns them: a line
  of denial, excuse or a doubling-down. They are never silent. Their cost is real and personal, not only the
  company's loss.
- Do not copy the calibration examples, the sample lines or the prompt's own quotes ('nobody is irreplaceable', 'name
  your number', 'do you know who I am'). Write the antagonist's own lines in their own voice.
- The narrator is honest, calm and capable from the first line. They are never ordered to do something wrong,
  never agree to a scheme, and do not lie, forge, sabotage or leak private data. Their power is a fact, a
  document, a skill, a role or a patience that the antagonist ignored. Do not open with a moral dilemma or a
  procedural set-up; open on the injustice or the fallout, in one concrete moment (see the hook rules).
- Compress the set-up. Spend no more than the first fifth on who the narrator is and what they really have
  (the real clients and numbers; who actually pays, hosts or holds the key; the lease, will or contract), and
  plant it early. The payoff is the moment the listener realises how much depended on it.
- Then let it unravel in order, on screen. In a work or business story use time markers ('the first week',
  'the day the renewal was due') and a cost that rises each step. In a family, neighbour or social story it is
  the same shape at a smaller scale: the antagonist doubles down in front of an audience, then each line makes it
  worse for them. Use specific numbers and quoted lines, never a summary like 'things went badly'. Include one
  small reversal, where it looks as if the antagonist got away with it.
- The antagonist is undone by their own pride, words or choice. They double down, refuse to listen, and say
  the line that makes it worse. The narrator does not need to raise their voice: a calm, true, specific
  statement, a document read aloud, or a rule followed to the letter does the work.
- Dramatise the key confrontations in direct dialogue: the insult or firing, the moment the antagonist is
  undone, and above all the scene where the antagonist or the person above them has to face the narrator. A
  third of the story should be spoken. Keep speaker identity clear for a listener.
- The ending is a clear reversal that the narrator comes out ahead of, not just a punishment. Work stories:
  rehired for far more, or starting something that takes the clients. Others: the antagonist shown up in front
  of the same people, apologising, paying, leaving, or having to ask the narrator for help on the narrator's
  terms. State the concrete result (a number, a title, a signed paper, an empty chair at next year's table).
- Aim for the highest-stakes beat in the last quarter, in scene, then a short, specific, quiet closing detail.
  No moral lecture, no 'karma' speech, no long recap.
- Write for one narrator reading aloud in connected, conversational sentences with dry humour. Short impact
  lines are occasional emphasis. Avoid note-like introductions, repeated ellipses and all-caps.
- Keep it believable and non-graphic: no violence, no illegal revenge, no leaking of private data. The
  punishment is the social, financial or business consequence of the antagonist's own behaviour.
- Style examples are references only. Match their specificity and pace, never reuse plots or lines.
- For calibration only (invent a fresh equivalent, in a different setting, never copy these): the CEO's son, left in
  charge for a week, fires a dispatcher of twenty-six years in front of the floor for 'salary not justified by
  output', then ends up pleading with her on speaker when a hospital contract is stranded. A mother-in-law seats the
  narrator at the garage table and toasts 'the family who kept this roof' while the narrator, who quietly paid it off,
  lets her finish. A streamer mocks a cleaner's accent and demands she be fired, and his own livestream keeps
  running while he repeats it; the sponsor drops him by morning and she is offered the supervisor job.
"""

ENDING_RULE = ("The story peaks in the last quarter: the antagonist, or the person above them, is undone or has "
               "to face the narrator in scene, and the narrator ends clearly better off (rehired for far more, a "
               "rival venture winning the clients, the antagonist shown up in front of the same people, or terms "
               "the narrator sets). Give one concrete result (a number, a title, a signed deal, an empty chair), "
               "then one short specific closing detail. No moral, no karma speech, no recap.")

BEATS_ENDING = ("Use the middle beats for the unravelling, each one costing the antagonist more than the last, with "
                "a concrete number or quote and one false relief. The final beats are the antagonist (or the "
                "person above them) being undone or facing the narrator in scene, and the narrator ending "
                "clearly better off (state exactly how: pay, title, a new company, a signed paper, a public "
                "apology). End on one short, specific detail, not a moral.")

PREMISE_NOTE = ("For revenge, give each premise an antagonist the viewer can't stand (an arrogant, entitled, "
                "insufferable person, shown by a specific behaviour) and an injustice that makes the blood boil. "
                "'premise' names the narrator's edge and the antagonist's decision; 'twist' is the concrete payoff: "
                "how it unravels on screen, who has to face the narrator, and how the narrator ends clearly better "
                "off (a number or result). The narrator never schemes, lies, sabotages or is ordered to do something "
                "wrong. The injustice must hurt a specific, sympathetic person in front of witnesses, and the payback must come "
                "from the antagonist's own escalating behaviour and cost them something real, never a clause or a "
                "technicality, and the antagonist must lose something concrete they would miss, not just face. The narrator "
                "does not stage an ambush. Follow each constraint's arena: do not turn every premise into an office story. The constraints are loose "
                "inspiration: if two clash (a buzzword trait on a family villain, say), adapt or drop the part that does not fit "
                "so the premise is believable.")

HEADLINE = ("a first-person title, 12-22 words, Title Case, built on a reversal. Lead with the unfair moment "
            "or the insufferable person and tease the payoff with one specific number or detail, without giving "
            "it away (e.g. 'My Boss's Daughter Fired Me For Being Overpaid. Three Weeks Later, Our Biggest "
            "Client Called Me, Not Her.' or 'My Mother-In-Law Banned Me From Her Christmas. Then Her Guests "
            "Asked Who Owned The House.'). Honest: the story must deliver exactly what the headline promises")

GENRE_TEXT = (
    "first-person revenge story with an antagonist the viewer cannot stand, an injustice that makes their "
    "blood boil, and a satisfying, earned payback. The antagonist is arrogant, entitled or insufferable (a boss, "
    "relative, landlord, customer or friend) and wrongs the narrator in front of others. The narrator stays calm and "
    "honest, never schemes or lies, and the antagonist is undone on screen by their own pride, words or choices, "
    "one costly step at a time, until the narrator ends clearly ahead. No one is physically harmed."
)

RUBRIC_NOTE = """
This story is a REVENGE story: an antagonist you cannot stand, an injustice that makes your blood boil, and a
satisfying payback. Judge it for how satisfying it is, not for realism:
- hook: the unfair moment, or the fallout, or the insufferable person, in a specific quotable line. Score LOW if
  it opens with a moral dilemma, an order to do something wrong or a long set-up.
- antagonist: established early and shown (specific behaviour, quoted lines, certainty they are right), someone a
  viewer actively dislikes. Score LOW if they are faceless, cartoonish with no motive, or only described by adjectives.
- injustice: clear in one sentence, and unfair enough to make the listener angry. It should hurt a specific,
  sympathetic person in front of witnesses, with the antagonist cruel or smug about it. Score LOW (below 5) if it
  is only a rude demand that inconveniences the narrator.
- twist: score the payoff. It must show the antagonist's own words or decisions causing a visible, escalating
  cost, and the narrator ending clearly better off with a concrete result. Score LOW (below 5) if the narrator wins
  only by a trick, loophole, forged record, sabotage or malicious compliance, if the antagonist is merely fired by
  someone else off-screen, or if the win is vague.
- structure: set-up is quick and specific. The unravelling is a sequence with quoted lines and, where it is a
  work story, numbers and time markers. There is a scene where the antagonist or the person above them has to
  face the narrator.
- coherence: score LOW (below 5 on structure) when a failure has no visible reason (a resource was available and
  nobody used it, unexplained), when an object or person is in two places, when numbers do not add up, when a plant
  (a named person, event or item) is never used, or when the key unravelling is reported secondhand instead of in
  scene. Also LOW when the antagonist is silent or unharmed in the final scene.
- Score LOW (below 5 on twist) if the win is a document or statement read aloud and the antagonist loses
  nothing concrete (money, position, a promised gift, a deal, standing) or only a moment of embarrassment, if
  the narrator stages an ambush with prepared evidence, if more than four named people appear in the main scene
  or relationships are hard to follow by ear, or if an institution says something outside its job.
- Score LOW for a payoff that is a technicality (a clause, policy, bylaw or fee read out: 'well, actually'),
  a payoff that costs the antagonist nothing they would miss, more than one coincidence, a passive or complicit narrator, a payoff that happens off-screen, and a moral or karma speech.
"""

JUDGE_NOTE = """This is a revenge story. Judge which is more satisfying to hear: an antagonist you cannot stand,
a blood-boiling, clearly stated injustice that hurts someone sympathetic in front of witnesses, a calm and honest narrator, an antagonist who causes their own downfall in
escalating, specific steps in front of other people, and a scene where they have to face the narrator, who ends
clearly better off. A win through a trick, a loophole, a technicality ('well, actually'), malicious compliance or sabotage, a faceless villain, a
complicit narrator, a vague payoff, a long set-up or a moral lecture is a flaw. Penalise a win that is only a document read aloud, a narrator who stages an ambush, an antagonist who loses nothing
they would miss, and a cast or family tree that is hard to follow by ear. Penalise a story that does not hang together: unexplained failures, stray plants, numbers that do not add up,
objects that move without explanation, a payoff reported secondhand, or a silent antagonist at the end.
Ignore differences in length."""

CONTINUITY_NOTE = """- a failure with no visible reason: something that could have prevented the problem was available (a binder,
  a record, a person, a warning) but the story never says why nobody used it
- an object, document or person that is in two places, or reaches a scene with no explanation
- numbers that do not add up (a saving, salary, contract value, count of days or weeks) or contradict each other
- a named person, event or object introduced and never used again (a stray plant)
- the main unravelling or payoff only reported secondhand ('someone told me the rest') instead of happening in scene
- the antagonist absent or silent in the final scene, or suffering no consequence
- a family or cast whose relationships are unclear or contradictory (who is whose parent, spouse or child; two names
  for one person; a relative called by a role that does not fit)
- an institution (bank, court, registry, employer) saying or doing something outside what it really does"""

BAIT = ("a smug, dismissive antagonist with one original, quotable line that viewers will repeat (invent it; do not use a "
        "stock phrase), and a narrator who is calm and polite throughout, so viewers argue about whether the "
        "payback was fair or went too far")

WILD = ("one absurdly specific, deadpan detail inside the unravelling (the exact fee quoted on the call, the exact "
        "number of days a client waited, a rival's sign printed before the narrator had even left, the exact "
        "sentence the antagonist said before the room went quiet) that viewers argue could not really have happened")
