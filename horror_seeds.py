"""Horror-specific writing rules and random story seeds.

Why seeds: a small local model shown its own recent premises copies them (the library filled with
"a freelancer finds her own work appearing elsewhere"). Picking the mechanism, setting, narrator and
ending in code guarantees each premise in a batch starts from something different.
"""
import random

# Psychological horror: the narrator's own perception, memory or identity is what cannot be trusted.
PSYCHOLOGICAL = [
    "the narrator slowly realises their memories of the last few weeks do not match the evidence (dates, photos, receipts)",
    "everyone around the narrator agrees on a version of events the narrator is certain never happened",
    "the narrator finds notes in their own handwriting that they do not remember writing, giving instructions",
    "the narrator is losing time in small, regular gaps, and something is happening in them",
    "a loved one is convinced the narrator is someone else, and the narrator cannot prove otherwise",
    "the narrator wakes each morning to find the home arranged for someone who is not them",
    "the narrator becomes certain that someone has been living a second life as them, and nobody else sees a problem",
    "the narrator can no longer tell whether the calm voice that keeps reassuring them is their own thoughts",
    "a routine the narrator follows without thinking turns out to be protecting them from something they have forgotten",
    "every person the narrator meets starts to repeat the same phrase, with the same pause, and the narrator is the only one who hears it",
    "the narrator realises the people they trust are quietly managing them, and keeping up a story about why",
    "a sleep problem: what the narrator does between midnight and dawn is documented by their own devices",
]

# Body horror: the body is changing or behaving wrongly. Unsettling and clinical, never gory.
BODY = [
    "a patch of skin or a small growth that is slightly different each morning, and a pattern in how it changes",
    "the narrator's body begins doing small things on its own: a hand that opens, a mouth that moves while silent",
    "the narrator's reflection, voice or handwriting is changing a little at a time into someone else's",
    "a new sensation or sound inside the narrator's body that keeps time with something outside it",
    "teeth, nails or hair that are not the narrator's own, appearing and being quietly accepted by everyone",
    "the narrator is slowly losing a sense (taste, pain, the feeling of their own face) and gaining something else",
    "an old scar, birthmark or injury that is spreading, or that others can see and the narrator cannot",
    "the narrator's body seems to be preparing for something: appetite, sleep and posture all changing in step",
    "a doctor, test or scan that shows something that should not be there, handled by staff who seem unsurprised",
    "something that moves under the skin only when the narrator is still and listening",
    "the narrator's family all develop the same small physical change, one person at a time",
    "the narrator is aging, shrinking, or growing, a few millimetres per day, and the only proof is a tape measure",
]

# External uncanny: used less often, and always tied to something happening to the narrator personally.
MECHANISMS = [
    "a house rule left by the previous occupant, and what happens the first time it is broken",
    "a family member who is subtly wrong: right words, right face, wrong in a way only the narrator notices",
    "the same stranger appearing at the same time, in a different place, getting a little closer each time",
    "a room, door, step or floor that is not on any plan of the building",
    "a recording (dashcam, baby monitor, voicemail, doorbell camera) that shows something the narrator did not see",
    "a route that takes longer every time, or a road that returns to the same turning",
    "a missing person that everyone else insists never existed",
    "objects in the home moved a few centimetres each night, in a pattern that slowly becomes clear",
    "a voice that imitates someone the narrator loves, calling from outside at night",
    "a job with one unexplained instruction that must never be broken (do not answer the door at 3am, do not count the guests)",
    "a whole community that behaves in perfect sync, and a newcomer who is slowly being fitted in",
    "an inherited object, key or letter that comes with instructions nobody explains",
    "a customer, patient or caller who knows something they cannot possibly know, and returns every night",
    "an animal, child or elderly relative reacting to something in the room that the narrator cannot see",
    "a sound in the walls, vents or woods that answers when the narrator answers it",
    "a photograph, mirror or video call where one person is a half second behind",
    "a game, ritual or counting rhyme from childhood that turns out to be a set of real rules",
    "a place that is only open or only reachable at one particular hour",
    "a neighbour or housemate whose daily routine never changes, down to the second, until one night it does",
    "something that only moves when nobody is looking directly at it, discovered by accident",
]

SETTINGS = [
    "a 24-hour petrol station on a quiet road",
    "a night ward in a small hospital",
    "a rented cabin out of season",
    "a block of flats with a lift that sometimes stops on a floor that does not exist",
    "a ferry crossing, a long coach journey or a motorway service station",
    "a storage-unit facility checked at night",
    "a new-build estate where most houses are still empty",
    "a school or office after everyone has gone home",
    "a hotel night desk",
    "a caravan park in winter",
    "a hospice or care home night shift",
    "a farm or isolated cottage with bad signal",
    "a call centre, radio station or switchboard overnight",
    "a long-haul lorry route or taxi shift",
    "a university halls corridor during the holidays",
    "a lighthouse, reservoir, pumping station or other remote workplace",
    "a sublet room found online, with one odd condition in the listing",
    "a hiking trail, campsite or forest road",
    "a childhood home being cleared after a death",
    "a laundrette, car park or shopping centre at closing time",
]

NARRATORS = [
    "a night-shift worker in their fifties",
    "a recently separated father",
    "a student in their first year away from home",
    "a paramedic or care worker",
    "a retired person living alone",
    "a new homeowner, newly moved in",
    "a long-distance driver",
    "a teenager babysitting or home alone",
    "a skeptical engineer or electrician",
    "a man in his thirties working a security job",
    "a mother of two young children",
    "an older sibling looking after a younger one",
    "a delivery driver",
    "someone who has just started a new job",
]

# How the story ends. Horror lingers: no reassurance, no tidy explanation of the entity.
ENDINGS = [
    "the final line shows the narrator has already crossed the point of no return, said calmly",
    "the wrongness is still happening as the narrator writes this, and a new detail appears in the last sentence",
    "the narrator escaped, but one small detail shows it was never fooled",
    "the reassuring explanation the narrator was given turns out to be the worst possible one",
    "the narrator realises that the thing they trusted all along was part of it",
    "a quiet final image that makes the reader reread the opening line",
    "a closing instruction to the reader that the narrator knows is already too late",
    "the narrator's own routine has quietly changed, and they have not noticed until now",
]

# The story's shape, to avoid every video being a first-person account in the same register.
FORMS = [
    "a plain first-person account told after the fact",
    "a warning posted to strangers online, written in a hurry",
    "notes typed quickly during a bad night, mostly in present tense",
    "a statement given to someone, sticking to facts, with growing unease underneath",
    "a story told to a friend, with the odd aside",
]

# Premise shapes the saved library is already saturated with. Banned for new horror premises.
BANNED = (
    "- a worker, freelancer or volunteer who discovers their own work, words, designs, code or personal "
    "details appearing somewhere they should not, while a boss or director insists it is a coincidence or mistake\n"
    "- anonymous messages from someone who claims to know the narrator's fears or past and offers to 'help' them\n"
    "- any premise that begins 'starts noticing' or 'starts receiving'\n"
    "- a narrator whose job is freelance creative, administrative or online work\n"
    "- an authority figure who 'insists it is a mistake'"
)


def seed_lines(n, rng=random):
    """n numbered constraints, each with a different mechanism, setting and narrator."""
    def pick(options, k):
        pool = list(options)
        rng.shuffle(pool)
        while len(pool) < k:  # more premises than options: reuse, but only after every option has been used
            extra = list(options)
            rng.shuffle(extra)
            pool += extra
        return pool[:k]
    # Mostly psychological and body horror; the external uncanny is the minority.
    kinds = [("psychological", PSYCHOLOGICAL)] * 4 + [("body", BODY)] * 4 + [("external", MECHANISMS)] * 2
    chosen = [rng.choice(kinds) for _ in range(n)]
    used, mechanisms = set(), []
    for kind, options in chosen:
        free = [o for o in options if o not in used] or options
        mechanisms.append((kind, rng.choice(free)))
        used.add(mechanisms[-1][1])
    settings, narrators = pick(SETTINGS, n), pick(NARRATORS, n)
    return "\n".join(
        f"{i + 1}. Type: {mechanisms[i][0]} horror. Wrongness: {mechanisms[i][1]}. Setting: {settings[i]}. "
        f"Narrator: {narrators[i]}. "
        f"Final sting after the climax: {rng.choice(ENDINGS)}. Told as: {rng.choice(FORMS)}."
        for i in range(n))


CRAFT = """- This is real horror: psychological or body horror in the style of online no-sleep forums, meant to leave the
  listener disturbed, not just spooked. Dread is the product, not conflict. The narrator is an ordinary,
  believable person, and the horror is happening to them: to their mind, memory, identity or body.
- Make it personal and intimate. The most frightening thing is what the narrator slowly realises about
  themselves or their own body, and what that means for the people close to them. Treat the narrator's
  doubt as part of the horror: they can no longer trust what they remember, feel or see.
- Body horror is clinical and precise, never gory: a measured description of a change (what it looks
  like, where, how it differs from yesterday) is more disturbing than blood. No graphic injury, mutilation
  or gore, no self-harm, no harm to children.
- Open on the wrongness itself, in the first sentence (see the hook rules), then fill in the ordinary world
  around it. Give that detail a precise, checkable specific (the time, the number of steps, the exact
  words said, what was in the second chair) rather than a vague feeling. Specifics are what make it
  unsettling; adjectives like 'creepy' and 'eerie' are not.
- Establish a rule or pattern of the wrongness early, then escalate by breaking it, tightening it or
  showing the narrator has misunderstood it. Each paragraph shows a new, worse implication.
- Restraint beats gore. Imply the threat, show it for one sentence, then cut away. Never describe the
  entity fully and never explain what it is, what it wants or why. The listener's imagination does that.
  Leave one question open that the listener will keep thinking about afterwards (not about what happened).
- The narrator behaves plausibly and rationalises at first, then tests the wrongness (checks the camera,
  asks someone, goes back). Fear shows in small physical details and what the narrator avoids doing.
- Keep dialogue short and strange. A line that is almost normal but wrong lands harder than a
  confrontation. Do not stage arguments, accusations or an antagonist who doubles down.
- Write for one narrator speaking aloud: plain, conversational, short sentences when the dread peaks.
  No melodrama, no exclamations, no screaming, no purple description.
- The story must CULMINATE. Spend the last third building to a climax that happens in real time, in
  scene: the narrator does something decisive (opens the door, tests the rule, checks the proof, runs,
  answers, looks) and the worst implication becomes undeniable and personal. Dramatise the moment
  sentence by sentence; never summarise it or report it afterwards.
- The climax must cost the narrator something irreversible: a person, their certainty, their name, a
  part of their body, or their place in the world. After it, nothing is the same.
- Then a sting of one to three short sentences: a final specific fact or image that makes it worse. It
  is not an explanation and not reassurance. The last line is the most unsettling one.
- Never end by waking up, "it was all in my head", a time-skip to a calm epilogue, police, arrests or
  tidy consequences, a passive realisation with no action, or regret ('I should have turned on the
  light'). Do not explain what the entity is. Leave one question open.
- It must make sense. Before writing, decide privately what is really happening and why (who or what is
  doing it, what it needs, what the rule is). Never state it, but every detail, the climax and the sting must
  follow from it, so a listener who thinks it over finds one consistent answer. Unexplained is fine;
  arbitrary is not. Keep ONE wrongness: do not stack unrelated changes (a tilt, a craving, grey nails and a
  delivery) that never connect.
- Plant and pay off. The climax and the sting must use something established in the first half (the rule,
  the object, the phrase, the person). Never introduce the key fact in the final third ("I realised I had
  already delivered the crate") without an earlier moment that quietly set it up. Every named person and
  odd detail either matters later or is cut.
- Stay in scene and stay consistent about the narrator's agency: say whether they choose, resist or are
  controlled, and keep to it. Show events as they happen, with concrete things people do and say. Avoid
  abstract or metaphorical description of the wrongness ('geometry of my skull', 'tectonic shift', 'structural
  realignment'): describe what could be photographed or heard.
- Style examples are references only. Match their patience and specificity, never reuse plots or lines.
"""

ENDING_RULE = ("Spend the last third building to a climax in real time, in scene: the narrator does something "
               "decisive and the worst implication becomes undeniable, at an irreversible cost. Then one to three "
               "short sentences of final sting. No waking up, no calm epilogue, no explaining the entity, no reassurance.")

BEATS_ENDING = ("Reserve the last third for escalation to a CLIMAX scene in which the narrator acts and something "
                "irreversible happens to them (state exactly what is lost), then a one to three sentence sting that "
                "makes it worse. No waking up, no calm epilogue, no police or tidy consequences, no explaining the entity.")

PREMISE_NOTE = ("For horror, the 'twist' field must be the concrete climax and sting: what the narrator does in the "
                "final scene, what it costs them, and the last specific image. A vague realisation ('they realise "
                "they were being watched') is not enough. Also give the hidden logic: one private sentence, never to be "
                "told, of what is really happening, plus the early detail that the climax pays off.")

HEADLINE = ("a shocking first-person title, 8-18 words, in the style of no-sleep forum posts. Lead with the most "
            "disturbing specific fact and make the stakes clear: a time, a number, a person, what changed. State it "
            "plainly, with no exclamation marks, and never explain it. It must be something the story really "
            "contains, and it must not be gory "
            "(e.g. 'My Wife Has Been Dead For Three Weeks. She Still Makes My Coffee Every Morning.')")

GENRE_TEXT = (
    "first-person psychological or body horror in the style of online no-sleep forums. An ordinary narrator "
    "notices one detail about their own mind, memory, identity or body that is wrong. The wrongness follows a "
    "pattern that escalates to a climax in which the narrator acts and loses something irreversible. "
    "The cause is never explained, and a short, disturbing final sting follows the climax. "
    "Disturbing through intimate, precise detail and implication, never through gore."
)

RUBRIC_NOTE = """
This story is HORROR for a no-sleep style channel. Judge it as horror, not as a drama:
- hook: a specific, flatly stated wrong detail beats a generic scare, and it must be shocking enough to stop a
  scroll. The horror should be intimate: it happens to the narrator's mind, memory, identity or body.
- twist: score the climax and final sting. It needs an in-scene climax where the narrator does something
  decisive and loses something irreversible, then a short unsettling sting. Leaving the entity unexplained
  is fine and should not be penalised. Score LOW for an ending that is only a realisation or a description,
  a passive narrator, waking up or "it was in my head", a time-skip epilogue, police or tidy consequences,
  explaining the monster, a moral, or anything that releases the tension.
- coherence: the events must follow from each other and point to one consistent hidden answer. Score LOW
  (below 5 on structure and twist) when the climax or sting depends on a fact never planted earlier, when
  unrelated oddities pile up without connecting, when the narrator's agency contradicts itself, or when
  the prose is abstract metaphor instead of concrete scenes. An unexplained cause is fine; a story that
  makes no sense on reflection is not.
- pacing: dread builds steadily; each paragraph adds a new, worse implication.
- voice: a plain, believable narrator. Penalise melodrama, exclamations and stock phrases ('my blood ran
  cold', 'a chill ran down my spine').
- structure: a pattern or rule is established and then broken; the threat becomes personal. A planted
  detail may pay off, but the central mystery does not have to be solved. Ignore the instruction about
  motive, clues and aftermath above.
- Generic vague menace, and a threat made of rule-breaking bosses or coincidences instead of the uncanny,
  should score low on hook and twist.
"""

JUDGE_NOTE = """This is horror. Judge which is more frightening and unsettling when heard aloud: specific, flatly
stated wrong details, steadily building dread, restraint, and an ending that culminates: a climax scene where
the narrator acts and loses something, then a short sting. An unexplained mystery is a strength, not a flaw;
a passive realisation, a waking-up reset or a calm epilogue is a flaw. Penalise incoherence: a climax that is not set up, unconnected oddities, or contradictory narrator agency, and abstract metaphor in place of concrete scenes. Penalise melodrama, gore, stock scare phrases, explaining
the entity and tidy reassurance. Ignore differences in length."""
