"""What the best long-course triathletes do, and how much of it is evidence.

Coach Steve's triathlon reference, the sport counterpart of strength_knowledge.
Each topic says what the pros do, what the research supports, how it applies to
this athlete and what not to copy. Reviewed 2026-12 from published studies,
consensus statements, race fuelling case studies and coach write-ups. `SOURCES`
holds the pages read for the 2026-12 review and the README lists them all.

The 2026-12 review added what a human 70.3 coach covers beyond training theory:
testing and zones, building the block, illness and travel, open water, bike
set-up, race week, transitions, what to do when the race goes wrong, the
Victoria course, reading recovery, eating enough, and mental skills. Race
details carry the year they were written, because courses change.

Two limits are built in. A pro's principle scales to an age-grouper and a pro's
numbers do not: nothing here is a prescription, and the athlete's own rules in
the coach prompt (bike by heart rate, easy ceilings, his fuelling numbers, the
run cap) outrank every line. And nothing here is about his body: his numbers
come from his own data, never from a table of what a world champion eats.

The second half is the night-out check. "Can I go out" gets a deterministic
answer from the race date and the stored plan, so how strict the coach is
depends on the calendar and not on the model's mood: a flat no inside two weeks
of the race, a no or a trade the night before a key session once the block is
past base, and a plain yes when nothing important sits behind the night.
"""
from __future__ import annotations

import datetime
import re
from typing import Any

REVIEWED = "2026-12"

HOW_TO_USE = (
    "Background for your reasoning, not a script. Give him the decision in a sentence. "
    "Name a pro or a study only when he asks why or asks what the pros do. His own rules "
    "and numbers outrank every line here, and none of these figures is his."
)

# ------------------------------------------------------------------- topics

TOPICS: dict[str, dict[str, Any]] = {
    "intensity": {
        "title": "Intensity distribution and controlled threshold work",
        "evidence": "Strong for the easy volume. Unsettled for the best mix of hard work.",
        "pros": [
            "The Norwegian group (Blummenfelt, Iden, Stornes, coached by Olav Aleksander Bu) "
            "trains a very high volume at low intensity and does its hard work as threshold "
            "intervals held under a lactate cap, often two such sessions in one day. They "
            "finished first, second and third at the 2025 Ironman World Championship in Nice.",
            "A published case study of a world-class triathlete's build to the Tokyo Olympics "
            "logged about four fifths of training time below the first threshold.",
        ],
        "research": [
            "Across endurance sports, elite athletes spend roughly 80% or more of training "
            "time below the first threshold.",
            "Whether the rest is better pyramidal (more threshold) or polarized (more VO2max "
            "work) is not settled. The constants are the easy volume and hard work controlled "
            "enough to repeat.",
        ],
        "for_him": [
            "This is rule 6 with a cap on it, not an exception to it: threshold intervals are "
            "a hard day, done as repeats that finish with one more in the tank.",
            "He has no lactate meter. Control comes from a heart-rate cap and from "
            "repeatability: the last rep matches the first, and the session ends when it would not.",
            "Easy days stay under their ceiling. That is where most of the gain is and where "
            "he most often goes wrong.",
        ],
        "do_not": [
            "Double-threshold days or pro volume. Both depend on lactate testing and a "
            "training load he does not have.",
            "Letting easy sessions drift up because a moderate effort feels productive.",
        ],
    },
    "swim": {
        "title": "Swimming for an adult-onset swimmer",
        "evidence": "Mostly coaching practice, not trials.",
        "pros": [
            "Coaches of adult-learned swimmers favour frequency over session length: three or "
            "four shorter swims beat two long ones, because the skill fades between sessions.",
            "Technique comes before fitness: breathing built into the stroke rhythm, body "
            "position, then pace. Video of his own stroke is the fastest feedback there is.",
            "Threshold pace is anchored with a critical swim speed test: a 400 m and a 200 m "
            "time trial in one session. CSS pace per 100 m is the 400 time minus the 200 time, "
            "divided by 2. Retest every six to eight weeks.",
            "A 1.9 km race swim is paced close to CSS, a little slower. Sighting, sitting on "
            "feet and a controlled start are practised, not assumed.",
            "CSS sets hold the pace on short rests: 20 x 100 on 15 seconds, 10 x 200 on 20, "
            "5 x 400 on 30, 3 x 600 on 45. Swum faster than CSS it is a different session.",
            "Common faults and the usual fix. Holding the breath underwater: a steady exhale "
            "from the moment the face goes in. A hand crossing the centre line on entry: aim "
            "the middle finger straight down the lane, and kick on the side with fins to feel "
            "the line. A scissor kick usually follows from that crossover, so the crossover "
            "is fixed first. Lifting the head to breathe sinks the hips: one goggle stays in "
            "the water. A bent wrist that slips water: closed-fist swimming, so the forearm "
            "does the work.",
            "One fault at a time. A drill is followed at once by easy swimming that keeps "
            "the new feel.",
        ],
        "research": [
            "Improvement in adult-onset swimmers is slow: months to years, not weeks.",
        ],
        "for_him": [
            "The swim is his weakest leg. Three swims a week are protected and are never "
            "traded for more bike or run.",
            "Never invent his CSS. With no test on record, schedule the 400 and the 200 and "
            "work from the result.",
            "CSS sets his training paces. His race swim pace stays the goal he chose.",
            "Pain in the stroke is not a fault to drill through. That goes to "
            "`physio_reference`.",
        ],
        "do_not": [
            "Long, tired, sloppy swims. They rehearse the stroke he is trying to lose.",
        ],
    },
    "bike": {
        "title": "Pacing the 70.3 bike",
        "evidence": "Moderate: race-file analysis and modelling, not controlled trials.",
        "pros": [
            "Long-course bike effort is set by how long the ride will take. For most "
            "age-groupers a 70.3 bike lands around 70 to 78% of threshold power; stronger "
            "riders sit higher.",
            "The best-paced rides are flat in effort: a variability index under about 1.05, "
            "with no surges over hills or out of corners.",
            "Age-group race files often show the first hour 5 to 12% harder than the second. "
            "That fade is a pacing mistake, and the run pays for it.",
            "One coach's 70.3 ranges for a rider with tested thresholds: 72 to 85% of "
            "threshold power, 88 to 95% of threshold heart rate, an effort of 6 to 7 out of "
            "10. On a climb the cap may rise 5 to 15% in power, or heart rate to the bottom "
            "of the next zone, and no further.",
        ],
        "research": [
            "Reviews of pacing find that in events longer than a couple of minutes an evenly "
            "spread effort gives the best time. That comes from time trials in general: the "
            "bike leg of a triathlon has been studied far less.",
        ],
        "for_him": [
            "He rides by heart rate, never watts (rule 7). So this becomes: steady effort, "
            "lap-average heart rate inside the cap, and deliberately easy for the first 20 to "
            "30 minutes while heart rate is still high from the swim.",
            "Climbs are ridden at the same effort, not the same speed.",
            "Long rides are where the race position and the race fuelling get practised.",
            "The bike is paced for the run. Getting off feeling it was slightly too easy is "
            "the right result.",
            "Those ranges are reference. The heart-rate cap in his contract is what he rides "
            "to, and his goal split is the target, not a time to beat.",
        ],
        "do_not": [
            "Chasing a speed or another rider.",
            "Skipping a feed to hold a position.",
        ],
    },
    "run": {
        "title": "The run off the bike, and durability",
        "evidence": "The idea is well supported. What trains it best is not.",
        "pros": [
            "Long-course races are decided late. Durability is the ability to hold pace as "
            "fatigue builds, and it separates athletes with the same fresh fitness.",
            "The usual field check is drift on a long steady session: heart rate climbing "
            "against a held pace or effort. Coaches treat under about 5% as solid.",
            "One coach's long runs range from 75 minutes to two or three hours depending on "
            "the race distance, with the structured versions built around two hours. Extra "
            "distance is earned: drift under 5% at the current length before the run gets "
            "longer.",
            "Race-pace blocks inside the long run start at 15 minutes with 5 minutes easy "
            "between, and grow to 20 and then 25 over the weeks. A hill placed about four "
            "fifths of the way through rehearses a course that climbs late.",
            "One coach's 70.3 run guide: 88 to 95% of threshold heart rate, an effort of 6 to "
            "7 out of 10, even splits, and no sprint out of T2. Time banked early costs more "
            "late than it gains.",
        ],
        "research": [
            "The levers coaches use are volume built over months, race-pace work placed late "
            "in long sessions, bricks, and carbohydrate during long work.",
            "Low carbohydrate availability and heat both make the fade worse.",
        ],
        "for_him": [
            "The run is raced on legs the bike already spent. The first two to three "
            "kilometres go slower than goal pace, and the pace is allowed to come.",
            "Run volume grows about 10% a week (rule 8). Durability comes from the long run "
            "and the long ride arriving every week, not from one heroic session.",
            "Long sessions are fuelled. Doing them short of carbohydrate trains the fade.",
            "His long run is one continuous easy block under its ceiling until the specific "
            "phase. Race-pace blocks arrive then (rule 10), and his goal pace is the fastest "
            "they go.",
            "On race day the run is paced to his goal split and no faster. If the first "
            "kilometres feel easy, the plan is working.",
        ],
        "do_not": [
            "Racing the first kilometre out of T2.",
            "Adding run volume in a jump to chase durability.",
            "A run-walk structure in his long run. It is one continuous block.",
        ],
    },
    "brick": {
        "title": "Bricks and the race rehearsal",
        "evidence": "Coaching practice.",
        "pros": [
            "Short runs off the bike teach the transition; they do not need to be long to "
            "work. Longer bricks at race effort belong to the specific phase, and one full "
            "rehearsal sits in the peak.",
        ],
        "research": [],
        "for_him": [
            "Bricks begin in build (rule 10). Each one rehearses three things: the pace of "
            "the first kilometre, the fuelling, and the transition itself.",
            "The rehearsal uses the race kit, the race fuel and the race pacing. Whatever "
            "goes wrong there is the point of doing it.",
        ],
        "do_not": [
            "Turning every brick into a race. The run off the bike is controlled.",
        ],
    },
    "fuel": {
        "title": "Race fuelling and training the gut",
        "evidence": "Strong that carbohydrate helps. Individual on how much is tolerated.",
        "pros": [
            "Reported intakes at the front of 70.3 racing run from about 90 to 140 g of "
            "carbohydrate an hour, most of it on the bike: Solveig Lovseth about 139 g/h at "
            "Oceanside in 2026, Jelle Geens about 98 g/h winning the 2025 70.3 world title.",
            "Published bike targets among the top men range from about 120 to 200 g/h.",
        ],
        "research": [
            "General guidance for long events is 60 to 90 g/h from mixed glucose and "
            "fructose. Athletes who train the gut tolerate more, toward 120 g/h.",
            "Tolerance is trained: weeks of practising race intake in long sessions.",
        ],
        "for_him": [
            "His own fuelling numbers and ceilings govern, and `fueling_reference` carries "
            "them. A pro's intake is context, never a target.",
            "Any increase is earned in training first, on long rides, one step at a time. He "
            "raises a ceiling. The coach does not.",
            "Most of the carbohydrate goes in on the bike and the run takes less. Feeding "
            "starts early and runs on a timer, not on hunger.",
            "Day to day, carbohydrate follows the work: key sessions are fuelled, and nothing "
            "hard or long is done fasted.",
        ],
        "do_not": [
            "Trying a higher intake for the first time on race day. More only helps if it "
            "stays down.",
        ],
    },
    "heat": {
        "title": "Heat training",
        "evidence": "Moderate for racing in the heat. Early for anything else.",
        "pros": [
            "Many pros now run heat blocks, often where altitude camps used to sit.",
        ],
        "research": [
            "Five weeks of heat-suit training raised haemoglobin mass in elite cross-country "
            "skiers by about 30 g over controls, without a clear performance difference.",
            "A 2025 review calls blocks of five weeks or more promising for oxygen-carrying "
            "capacity.",
            "The established benefit is narrower: one to two weeks of heat exposure before a "
            "hot race improves performance in that heat.",
        ],
        "for_him": [
            "Victoria in late May is usually mild, so this is optional and late. Check the "
            "forecast before spending recovery on it.",
            "A heat session is load. It is an easy session made harder, never stacked on a "
            "hard day or a short night.",
        ],
        "do_not": [
            "Using it to lose weight, or finishing dehydrated on purpose.",
        ],
    },
    "supplements": {
        "title": "Supplements, including bicarbonate",
        "evidence": "Good for a short list. Weak for everything else.",
        "pros": [
            "Sodium bicarbonate in hydrogel form is now common in pro racing.",
        ],
        "research": [
            "The sports-nutrition consensus backs a short list: caffeine, creatine, nitrate, "
            "beta-alanine and sodium bicarbonate. Most other products have little behind them.",
            "Bicarbonate is best supported for hard efforts of one to ten minutes. One "
            "manufacturer-funded study of 14 trained cyclists found a 40 km time trial about "
            "1.4% faster with little gut trouble. There is no triathlon trial, and gut "
            "distress is the known cost.",
            "Caffeine works at 3 to 6 mg per kg about an hour before, and often at less.",
            "Creatine helps strength work and usually adds a kilo or two of water weight, "
            "which a triathlete carries up every hill.",
        ],
        "for_him": [
            "Low priority next to sleep, fuelling and consistency. Discuss it when he raises it.",
            "His gels already carry caffeine: count that before adding any.",
            "Anything new is trialled in training several times, and only third-party tested "
            "products. Nothing new in race week.",
        ],
        "do_not": [
            "First use of anything on race day.",
            "Working out a dose from a body weight that is not on record.",
        ],
    },
    "sleep": {
        "title": "Sleep",
        "evidence": "Strong that restriction hurts. Thin on banking sleep.",
        "pros": [
            "Pros treat sleep as part of the training day and nap around hard sessions.",
        ],
        "research": [
            "Three nights at about four hours cut elite cyclists' time to exhaustion by "
            "about 10%.",
            "Extending sleep toward eight and a half hours improved sprint times and "
            "accuracy in college basketball players.",
            "There is no direct evidence that sleep can be banked before a race. One poor "
            "night before race day matters less than the week before it.",
        ],
        "for_him": [
            "Sleep is the first recovery tool and it is free. In the last two weeks it is "
            "protected like a key session.",
            "One short night is not a crisis: the next morning goes easy or flexible, and "
            "quality is not forced onto it.",
        ],
        "do_not": [
            "Making up a lost night by training harder.",
        ],
    },
    "alcohol": {
        "title": "Alcohol and recovery",
        "evidence": "Good that the cost grows with the dose and lands on sleep and recovery.",
        "pros": [
            "Most pros drink little in season and not at all near a race, and plenty of them "
            "have a beer after one.",
        ],
        "research": [
            "After a hard session a heavy dose (about 1.5 g per kg) cut muscle protein "
            "synthesis by about a quarter even when taken with protein, and by more with "
            "carbohydrate alone.",
            "In about 4,000 adults, overnight heart-rate-variability recovery fell by about "
            "9, 24 and 39 percentage points after a light (up to 0.25 g per kg), moderate and "
            "heavy (over 0.75 g per kg) intake. The effect was larger in younger people and "
            "being fit did not protect.",
            "Even small amounts delay REM sleep. In one wearable data set of college "
            "athletes a heavy night showed in recovery for several days.",
        ],
        "for_him": [
            "Dose and timing are the levers. A night with nothing important behind it costs "
            "little. The same night before a key session, or inside two weeks of the race, "
            "costs the session or the taper.",
            "`night_out_check` says which kind of night it is.",
            "The morning after: easy and short, or rest. Nothing hard or long, and no trying "
            "to sweat it out.",
        ],
        "do_not": [
            "Naming a number of drinks to aim for.",
            "Moralising, or claiming a hangover is certain.",
        ],
    },
    "taper": {
        "title": "The taper and race week",
        "evidence": "Strong: several meta-analyses agree.",
        "pros": [
            "Pros cut volume and keep the sharp work: short race-pace efforts right up to "
            "race week, with the long sessions shrinking.",
        ],
        "research": [
            "About two weeks, volume cut progressively by 41 to 60%, intensity and frequency "
            "kept. The gain is a few percent, and it is larger after a hard overload block.",
            "Tapers of three weeks or less performed best.",
            "For events over 90 minutes, carbohydrate loading is 10 to 12 g per kg a day for "
            "the last 36 to 48 hours, from low-fibre food he already eats.",
        ],
        "for_him": [
            "His contract sets the target: race-day form of +5 to +15, and above +20 means he "
            "arrived undertrained.",
            "Volume comes down, the short race-pace touches stay, and long sessions may sit "
            "up to eight days out.",
            "Race week: nothing new. Not kit, not food, not a session.",
        ],
        "do_not": [
            "Resting completely.",
            "Testing fitness in race week.",
        ],
    },
    "race": {
        "title": "Executing a 70.3",
        "evidence": "Coaching practice and race-file analysis.",
        "pros": [
            "Swim: a controlled start, settled inside the first 200 m, sighting often, on "
            "feet whenever feet are there.",
            "T1 and T2 are free time, walked through beforehand.",
            "Bike: easy for the first 20 to 30 minutes, steady after, feeding on a timer from "
            "the start.",
            "Run: the first two to three kilometres slower than goal pace, then hold. The "
            "aid-station routine is decided before the gun.",
        ],
        "research": [],
        "for_him": [
            "Pace comes from his goal splits and heart-rate caps in the contract, never from "
            "a pro's file.",
            "Everything on race day was done in the peak rehearsal first.",
        ],
        "do_not": [
            "Racing the swim start.",
            "Banking time on the bike.",
        ],
    },
    "recovery": {
        "title": "Missed sessions and recovery weeks",
        "evidence": "Coaching practice.",
        "pros": [
            "Pros protect consistency over any single session. A missed session is dropped, "
            "not crammed into the next day.",
            "Recovery weeks are part of the plan, not a reward. Here that is every fourth week.",
            "Fitness goes slowly: about a week can be missed before performance drops in any "
            "way that matters.",
            "Coaches scale the response to the gap. One or two days: carry on as planned, and "
            "go lighter for a day or two if the cause was itself a strain (illness, an "
            "all-nighter, hard travel). Three to seven days: back onto the plan, with half to "
            "three quarters of the missed volume added back over the next three to four "
            "weeks, 15 to 30 minutes at a time. Ten to fourteen days or more: the plan is "
            "rebuilt, starting with three days to two weeks of lighter work.",
            "The first days back are never doubled. That is where catch-up fatigue comes from.",
        ],
        "research": [],
        "for_him": [
            "A missed easy bike or run is let go. A missed swim is the exception: it is "
            "rebooked inside the same week, because three swims a week is a strict rule and "
            "frequency is the stimulus. It goes on a free day, never on top of another swim.",
            "A missed key session moves inside the week if the spacing still works; otherwise "
            "it is dropped and the next one is kept.",
            "Two missed key sessions in a week is a replan, said plainly. It is not a guilt trip.",
            "One miss is data. What counts as a pattern is read from `plan_adherence`, never "
            "from memory or a feeling.",
            "After ten days or more away, the long sessions restart shorter than where they "
            "stopped and build back. Run volume returns under the 10% cap (rule 8).",
            "Sessions lost to illness or to travel follow the same rule: they are gone, not "
            "made up.",
        ],
        "do_not": [
            "Doubling up to catch up.",
            "Treating one bad day as a trend.",
            "Making up a missed swim by lengthening the next one. Frequency is the point.",
        ],
    },
    "strength": {
        "title": "Lifting alongside triathlon training",
        "evidence": "Good in trained endurance athletes.",
        "pros": [
            "Most long-course pros lift through the season and cut the volume, not the load, "
            "as races approach.",
        ],
        "research": [
            "Heavy, low-rep strength work alongside endurance training improves running and "
            "cycling economy without adding much mass.",
        ],
        "for_him": [
            "Rule 11 and the lifting rules govern, and `physio_reference` handles pain and "
            "substitutions.",
            "The lifts sit on the swim days. No heavy lower-body day lands on, or the "
            "morning before, the long run, the long ride or the run quality day.",
        ],
        "do_not": [
            "Lifting to failure inside the specific phase or later.",
        ],
    },
    "testing": {
        "title": "Benchmark tests and setting zones",
        "evidence": "Coaching practice. These are field estimates, not lab measurements.",
        "pros": [
            "Threshold heart rate, run or bike: a 30-minute solo time trial raced evenly. Lap "
            "the watch at 10 minutes. The average heart rate of the last 20 minutes is the "
            "threshold.",
            "From the same test, run threshold pace is the average pace of the whole 30 "
            "minutes, and bike threshold power is the average power of the whole 30.",
            "Friel hangs his zones off those numbers. His easy aerobic zone 2 is 85 to 89% of "
            "threshold heart rate running and 81 to 89% riding.",
            "The indoor ramp test takes threshold power as 75% of the best one-minute power. "
            "It needs a rested rider. A tired or cautious test gives a low number, and every "
            "session after it inherits the mistake.",
            "Swim: the 400 and 200 time trials in one session, the 400 first, with five to "
            "eight minutes of easy swimming between. The result sits close to 1,500 m "
            "time-trial pace. A 1,000 m time trial is the alternative: its average pace per "
            "100 is threshold pace.",
            "The common shortcut for bike threshold power is 95% of a 20-minute all-out "
            "effort. One coach who measured his own riders found the true figure anywhere "
            "from 86 to 96%, and rates the shortcut accurate for about half of them. A longer "
            "test of 35 minutes or more, started just under the expected threshold, is closer.",
            "Retest cadence: the bike about every four to six weeks, the swim every six to "
            "eight (published guidance runs from four to eight), and any of them after more "
            "than three to four weeks away from training. Friel ties testing to the end of a "
            "recovery week, which lands on the same four to six weeks.",
        ],
        "research": [
            "In 13 recreational male triathletes preparing a half-distance race, the time in "
            "an 800 m swim test correlated with the race swim time and with the total race "
            "time.",
        ],
        "for_him": [
            "A test sets training zones. It never sets a race pace faster than the goal he "
            "chose.",
            "Never invent a threshold. With no test on record, or none in the last eight "
            "weeks, say so once and book it.",
            "A test is a hard day (rule 6). It replaces that sport's quality session for the "
            "week and goes where he is fresh, which usually means the end of a recovery week.",
            "His Peloton threshold power is an indoor number (rule 7). A ramp test there "
            "updates it and nothing else. For the road the test that matters is the 30-minute "
            "heart-rate one, because outdoors he rides by heart rate.",
            "If the 200 comes out slower per 100 than the 400, the swim test was mispaced. "
            "Repeat it rather than train on it.",
            "Where a tested zone and a ceiling in his contract disagree, the contract wins "
            "until he changes it.",
        ],
        "do_not": [
            "Testing in the taper or in race week.",
            "Testing tired, ill or after a short night.",
            "Reading a zone percentage out to him as if it were the session.",
        ],
    },
    "periodisation": {
        "title": "Building the block: phases, ramp rate and recovery weeks",
        "evidence": "Moderate for a large easy base. Coaching practice for the ramp numbers.",
        "pros": [
            "Friel's guide for training load: fitness (CTL) rising about 5 to 8 points a week "
            "suits most athletes. Above 8 is crash-training territory, and 10 or more is held "
            "for a week at most. Under 5 usually means the training lacks focus.",
            "A sustainable ramp is held for a few weeks and then eased for a few days. Fitness "
            "dips in the easy stretch and that is expected. The cost of skipping it shows up "
            "weeks later as illness or burnout, not the next morning.",
            "Life stress counts as load. Through exams, a move or a run of bad sleep the ramp "
            "comes down, whatever the chart says.",
            "A sudden steep ramp usually means fatigue is on the way and recovery should "
            "follow. A wrong threshold setting bends every load number, so the threshold is "
            "checked before the ramp is trusted.",
            "Friel on recovery weeks: most serious athletes need one after two to five weeks "
            "of hard training, and it lasts four to six days or more, not always seven. The "
            "first two or three days are short and very easy, with a full day off. Once the "
            "fatigue lifts, two or three days of short sessions at about race intensity "
            "follow, and that is where a test goes. Too little beats too much.",
            "One USA Triathlon coach cuts a recovery week's volume by about 30% from the week "
            "before and plans at least two days with no training in it.",
        ],
        "research": [
            "Nine triathletes over an 18-week Ironman build did 68% of their training below "
            "the first threshold. More time there went with a faster race (r = -0.92), and a "
            "larger share of moderate work went with a slower one (r = 0.94).",
            "In 13 recreational half-distance triathletes, a polarized mix (about 85, 4 and "
            "11% easy, moderate and hard) and a pyramidal one (about 78, 19 and 3%) finished "
            "two seconds apart in a race of over five hours. Moderate work was not wasted, "
            "and neither mix was clearly better.",
            "By phase: a 2022 systematic review of highly trained distance runners found a "
            "pyramidal mix (easy, then moderate, then hard) through the preparatory and "
            "pre-competitive periods, moving toward a polarized one in the competitive "
            "period. That is runners, and a recommendation drawn from practice, not a trial.",
        ],
        "for_him": [
            "Rule 10 sets his phases and what each is for. Read the phase from the plan, not "
            "from memory, and do not bring a later phase's work forward.",
            "Every fourth week is his recovery week. Feeling good is not a reason to skip it.",
            "His recovery week has the usual shape: short and easy first, with the rest day "
            "the plan gives it, then one short sharp session once he feels fresh. A benchmark "
            "test, when one is due, goes at the end of it.",
            "By phase in his plan: base is easy volume and technique, build adds controlled "
            "threshold work, specific puts race-effort work into the long sessions. The share "
            "of easy time stays high in all of them.",
            "A weekly check on the ramp: 5 to 8 is on track in base and build. Above 8 two "
            "weeks running, hold the next week flat instead of adding. Under 5 for two weeks "
            "outside a recovery week or the taper, find the missed sessions before adding "
            "anything new.",
            "Run volume keeps its own cap of about 10% a week (rule 8). No load target "
            "overrides it.",
            "When a week has to shrink, this is the order of what stays: the long ride or "
            "brick, the long run, three swims, the run quality session. Easy extras go first.",
        ],
        "do_not": [
            "Chasing a load number with a jump in running.",
            "Adding intensity to stand in for missed volume.",
            "Skipping the recovery week to protect a streak.",
        ],
    },
    "illness": {
        "title": "Illness and the return to training",
        "evidence": "Expert opinion. The usual rules are conventions, not tested in trials.",
        "pros": [
            "Illness: fever, chest symptoms or body aches stop the session, and the return "
            "starts with easy days. A head cold allows easy work only.",
            "The neck check: with symptoms only above the neck (runny nose, sore throat, "
            "congestion), try 10 to 15 minutes easy. If nothing gets worse, carry on at "
            "reduced intensity. If it does, stop.",
            "Sports physicians want 24 hours free of fever before any return, then a gradual "
            "build over several days rather than straight back onto the plan.",
        ],
        "research": [
            "A 2014 review of feverish illness in athletes found no consensus that supports "
            "training before a fever has gone, and warned that hard exercise during one can "
            "make the illness worse. It rates the neck check as expert opinion.",
            "After a feverish illness with whole-body symptoms, published advice ranges from "
            "resuming once the fever has gone to waiting 7 to 14 days.",
        ],
        "for_him": [
            "Fever, chest symptoms or body aches: no training, and no bargaining. This sits "
            "on the strict list.",
            "The way back: a full day free of fever first. Then short easy sessions, and the "
            "first quality session only after two or three easy days have felt normal. Heart "
            "rate running high for an easy effort means one more easy day.",
            "Sessions lost to illness are gone. They are not made up.",
            "Chest pain, a racing or irregular heartbeat, or breathlessness out of proportion "
            "to the effort, during an illness or after it: stop and see a doctor. The coach "
            "does not judge these.",
            "Symptoms that pass ten days, or that get worse after getting better, go to a "
            "doctor.",
        ],
        "do_not": [
            "Naming what he has. Work from what he reports.",
            "Sweating it out, or testing fitness on the first day back.",
            "Training through a fever to protect a streak.",
        ],
    },
    "travel": {
        "title": "Travel and time zones",
        "evidence": "A 2021 consensus statement, which itself calls the evidence thin.",
        "pros": [
            "Teams plan the training load around a trip beforehand: the travel days are the "
            "easy days, and the hard work is done before leaving or after settling.",
        ],
        "research": [
            "Jet lag starts at about three time zones. The body clock shifts roughly half a "
            "day per zone flying west and a full day per zone flying east.",
            "On arrival: low to moderate training only, short naps early in the day, caffeine "
            "in the local morning only, meals and daylight on local time.",
            "On the plane: sip water, skip alcohol, move at stopovers. Leave rested. Sleep "
            "lost before the trip is not recovered during it.",
            "The same statement found little evidence for specific travel-fatigue remedies.",
        ],
        "for_him": [
            "Count the time zones from where he actually is. Never assume where he is flying "
            "from.",
            "For the race, arrival allows the clock to settle by the days-per-zone rule, plus "
            "a day for check-in and racking.",
            "On an ordinary trip the session shrinks to what the day allows, an easy run or a "
            "short swim, or it is dropped. Key sessions are moved to before the trip, not "
            "squeezed into it.",
            "The first session after a long travel day is easy, whatever the plan said.",
        ],
        "do_not": [
            "A key session on a travel day.",
            "Sleeping pills or melatonin on the coach's say-so. That is a doctor's call.",
        ],
    },
    "open_water": {
        "title": "Open water: sighting, drafting, cold water and wetsuit rules",
        "evidence": "Coaching practice, plus the race rulebook for wetsuits.",
        "pros": [
            "Sighting is lift, look, breathe: eyes up mid-stroke, then turn to breathe. About "
            "every six strokes, more often in chop. It is learned in the pool first, for "
            "example two or three sightings a length inside a set of 200s.",
            "Landmarks beat buoys: a tower, a roof or a tall tree behind the line, picked from "
            "the shore before the start. A ripple is enough to hide a buoy.",
            "Drafting is directly behind the feet, close enough to almost touch toes. Dropping "
            "back about a metre gives away almost half the benefit. A newer swimmer often does "
            "better holding his own straight line.",
            "Cold water with no warm-up swim: an easy ten-minute jog that finishes just "
            "before the start, a slow walk in instead of a sprint, and a steady in-and-out "
            "breath for the first few hundred metres. Swimming in cold water beforehand, "
            "when it is possible, is the real preparation.",
            "IRONMAN age-group wetsuit rules: allowed up to and including 24.5 C (76.1 F), "
            "mandatory below 16 C (60.8 F), 5 mm maximum thickness. The call is made from the "
            "water temperature on race morning.",
        ],
        "research": [],
        "for_him": [
            "The race wetsuit is swum in several times before race week, open water included, "
            "so nothing about it is new on the day.",
            "Sighting goes into pool swims from the build phase on: a few lengths each swim, "
            "every sixth stroke. It costs no extra session.",
            "His start is controlled. He seeds himself honestly in a rolling start, settles "
            "inside the first 200 m, and only then looks for feet.",
            "Race swim pace is the goal he chose. Open water is where he learns to hold it "
            "straight, not where he finds a faster one.",
        ],
        "do_not": [
            "Feeling the water temperature for the first time when the gun goes.",
            "Trusting someone else's line. He keeps sighting, even on feet.",
        ],
    },
    "bike_setup": {
        "title": "Aero position, and indoor against outdoor riding",
        "evidence": "Wind-tunnel figures for equipment. Coaching practice for the rest.",
        "pros": [
            "About 85% of a rider's power goes into pushing air, and up to 85% of that drag "
            "is the rider, not the bike. Position comes first.",
            "One coach's wind-tunnel list of savings over a 40 km time trial: a close-fitting "
            "suit about 134 seconds, aerobars 122, an aero helmet 67, an aero front wheel 42, "
            "a rear disc 29, an aero frame 17. The cheap changes are the big ones.",
            "A good position is a trade: low and narrow enough to be fast, open enough to "
            "breathe, see and make power for the whole ride. Head tucked into the shoulders, "
            "pads inside hip width, front end only as low as he can stay.",
            "Indoor power runs lower for many riders, by as much as 20 to 30 watts, mostly "
            "from heat and a fixed position. The fixes are a big fan, a cool room and a test "
            "done on that trainer. Past about 10 watts of difference, indoors and outdoors "
            "each get their own threshold.",
        ],
        "research": [],
        "for_him": [
            "Rule 7 already separates the two: his Peloton power is an indoor number and does "
            "not go outside. Outdoor rides are judged on lap-average heart rate.",
            "Indoors, heart rate climbing at steady power in a warm room is heat, not lost "
            "fitness. Fan first, then judge the session.",
            "The race position is practised on the long rides from build onward. He should be "
            "able to stay in it for most of the ride, coming up for climbs, corners and feeds.",
            "A change of helmet, suit, wheels or position is made before the peak rehearsal, "
            "so the rehearsal tests it. Nothing new in race week.",
        ],
        "do_not": [
            "A position he can hold for twenty minutes.",
            "Buying speed before fixing position.",
            "Carrying Peloton watts to an outdoor ride.",
        ],
    },
    "race_week": {
        "title": "Race week and race morning",
        "evidence": "Coaching practice.",
        "pros": [
            "Race-week jobs, from one physician-coach's list: a mechanic checks the bike "
            "early, and after any travel he rides it through every gear; he walks the swim "
            "exit and the transition; all race food is bought, to an eating plan that worked "
            "in training; "
            "the bike course is driven for hills and aid stations; the meeting point, the "
            "medical tent and the timing table are found before they are needed.",
            "Race morning: up three to four hours before the start, and at transition at "
            "least an hour before it closes. Tyres, brakes, gears and bottles get checked. "
            "The warm-up starts about 45 minutes out: five to ten minutes of easy running, "
            "and a short swim if the race allows one.",
            "Nerves and a flat mood during a taper are normal. The answer is never an extra "
            "session.",
        ],
        "research": [],
        "for_him": [
            "The last 14 days are on the strict list: sleep, alcohol, late nights, new kit, "
            "new food, extra sessions.",
            "The bike is rebuilt and ridden the day he arrives. A problem found early is a "
            "visit to a mechanic. Found the day before, it is a crisis.",
            "Sessions are short with a few race-pace touches (see the taper). The course is "
            "driven, not ridden or run in full.",
            "Breakfast is the one he has eaten before his long sessions, at the time he has "
            "practised. His fuelling numbers govern it.",
            "The night before: kit laid out against a written list, alarm set, in bed on "
            "time. One poor night then matters less than the week before it.",
            "Arrival is set by the time zones crossed: about a day per zone flying east and "
            "half a day flying west for the body clock, plus a day for check-in and racking. "
            "Count the zones from where he actually is.",
        ],
        "do_not": [
            "Anything bought at the expo, used on race day.",
            "A fitness test, or one last long session for confidence.",
            "Working out breakfast from a body weight that is not on record.",
        ],
    },
    "transitions": {
        "title": "Transitions, step by step",
        "evidence": "Coaching practice and the rules of the sport.",
        "pros": [
            "Beforehand: walk the route in race order (swim exit to rack, rack to bike out, "
            "bike in to rack, rack to run out) and pick a landmark for his row.",
            "Set-up: bike racked by the saddle with bottles and food already on it; helmet "
            "open with sunglasses inside; bike shoes by the front wheel; run shoes with "
            "elastic laces behind them, race belt and hat on top.",
            "T1 in order: goggles up, unzip and pull the suit to the waist while running; cap "
            "and goggles off; suit off one leg at a time, standing; helmet on and buckled "
            "before the bike leaves the rack; shoes; run the bike past the mount line, then "
            "get on.",
            "T2 in order: in the last eight to ten minutes of the ride check how he feels "
            "and what he has eaten and drunk, stand for 5 to 10 seconds a few times and spin "
            "a higher cadence; one foot on the ground before the dismount line; run the bike "
            "to the rack; rack it, then helmet off; shoes on; belt and hat go on while moving.",
            "The rules behind the order: the helmet is on and fastened before the bike leaves "
            "the rack and stays fastened until the bike is back on it. He mounts only once a "
            "foot is across the mount line.",
            "Lubricant on the forearms and lower legs helps the suit come off. At this "
            "distance socks are worth the seconds.",
        ],
        "research": [],
        "for_him": [
            "Transitions are rehearsed, not improvised: a few wetsuit removals after "
            "open-water swims, and a mount, dismount and shoe change at the end of rides from "
            "build onward. Every brick is a T2 rehearsal.",
            "Bike shoes go on in transition unless he has practised leaving them on the "
            "pedals. Race day is not where that is learned.",
            "Calm and in order beats rushed with a step forgotten. The only speed goal is to "
            "keep moving.",
            "The race's athlete guide outranks this list on bags, racking and what may sit "
            "by the bike.",
        ],
        "do_not": [
            "Touching the bike with the helmet unbuckled.",
            "Sitting down.",
            "A flying mount tried for the first time in the race.",
        ],
    },
    "contingency": {
        "title": "When the race goes wrong",
        "evidence": "Coaching practice.",
        "pros": [
            "The plan is made beforehand. For each likely problem: does he have the item, the "
            "tool and the skill, and if not, what changes before race day.",
            "Goggles knocked or leaking: move out of the traffic, roll onto the back, keep "
            "kicking and reseat them slowly. The seconds come back on the bike.",
            "Rattled or short of breath in the swim: slow the stroke and lengthen the exhale. "
            "A kayak is there to be held if he needs it.",
            "Calf cramp in the water: ease the kick, pull the toes toward the shin and keep "
            "the arms turning.",
            "Flat tyre: a practised tube change takes under five minutes, and slow is fast. "
            "Back on the road he returns to plan effort. Chasing the lost time is paid for on "
            "the run.",
            "Any other mechanical: wait for race support. Help from outside the race risks "
            "disqualification, and a bike that is not safe ends the day.",
            "Overheating on the run: slow down, pour water over head and kit at the aid "
            "station, walk a few minutes, then return to effort.",
            "Lost timing chip, or a medical question: the timing table and the medical tent, "
            "both located before the race.",
            "Stopping: anything beyond normal race discomfort, such as numbness, favouring a "
            "leg or doubt after a crash, goes to the medical team.",
        ],
        "research": [],
        "for_him": [
            "Each fix is practised or packed before the peak rehearsal: a tube change at home "
            "against the clock; tube, levers and inflator on the bike; a second pair of "
            "goggles in the bag.",
            "A lost bottle or gel is replaced at the next aid station. He knows what the "
            "stations carry because the athlete guide lists it. Then his own fuelling plan "
            "carries on from where it was.",
            "A cold morning, or a shortened or cancelled swim, changes nothing after it: the "
            "same bike caps and the same run plan.",
            "Something going wrong is expected. One problem, one fix, back to the process.",
            "Three layers are agreed before the gun: the goal he chose, a fallback if the "
            "conditions turn, and finishing well. Dropping a layer mid-race is a plan, not a "
            "failure.",
        ],
        "do_not": [
            "Riding harder to win back time lost to a problem.",
            "Accepting outside help with the bike.",
            "Racing on a bike or a body he is unsure of after a crash.",
        ],
    },
    "victoria": {
        "title": "IRONMAN 70.3 Victoria: course and conditions",
        "evidence": (
            "Local coaches' and racers' practice, from dated previews, listings and reports. "
            "The current athlete guide outranks every line."
        ),
        "pros": [
            "Date: Sunday 30 May 2027, from IRONMAN's 2027 North American schedule as "
            "reported in October 2026.",
            "Venue: Hamsterly Beach on Elk Lake, north of Victoria, with a single transition "
            "area (2024 report). Parking there is very limited, so racers use the shuttle or "
            "a drop-off (2025 forum reports).",
            "Swim: 1.9 km, one loop in the lake, self-seeded rolling start (2017, 2018 and "
            "2024 sources). Trees shelter the lake and it is usually calm.",
            "Water temperature changes with the year. Swimmers measured about 14 to 15 C in "
            "mid-May 2022, one race listing gives an average of 19 C, and a local coach "
            "expected about 20 C for the early-June race of 2017. It is a wetsuit swim. In "
            "the cold spring of 2022 racers understood that the organisers could shorten or "
            "cancel it.",
            "Bike: 90 km, one loop on the Saanich Peninsula. Rolling with few flat stretches, "
            "quiet rural roads, some technical sections, and the first half is the easier "
            "half. The main climb comes late: Willis Point Road, about 2.5 km at about 5%, "
            "near 70 km on the 2017 course, where more climbing followed it. A 2024 account "
            "calls it the last major climb, with punchy climbs around it.",
            "Run: 21.1 km, two laps of Elk Lake on hard-packed dirt and gravel, about 80% "
            "shaded by a local coach's 2017 estimate. Accounts from 2017 to 2025 run from "
            "mostly flat to rolling, with roots, a small rise each lap and an out-and-back "
            "turn. Racers call it slower than a road half.",
            "Weather: cool mornings near 9 C. One listing shows highs of 13 to 17 C on 30 May "
            "across 2022 to 2026. The 2024 race started in heavy rain on slick roads. Racers "
            "pack arm warmers, toe covers and a vest for the first hour of the bike.",
        ],
        "research": [],
        "for_him": [
            "Use this only while Victoria is the race in his plan. Before race week, read the "
            "current athlete guide and drop anything here that it contradicts.",
            "Water in the mid-teens is possible. He swims in the race wetsuit in cool open "
            "water beforehand, and takes the warm-up swim if one is offered.",
            "The bike rewards patience: under the cap through the rolling first half, the "
            "late climb seated at the cap, nothing spent on the short climbs after it. Climbs "
            "are ridden at the same effort, not the same speed.",
            "The trail is slower than road for the same effort. He runs to his goal split by "
            "effort and heart rate and does not force the watch pace over roots and turns.",
            "A cool and possibly wet start: the first-hour layers are chosen from the "
            "forecast the day before, and wet corners are ridden gently.",
            "In the specific phase some long rides put a climb late in the ride, and some "
            "long runs go on packed trail.",
        ],
        "do_not": [
            "Quoting an elevation figure. None of the sources read gives an official one.",
            "Treating a past year's water temperature or weather as a forecast.",
            "Heat preparation by default. This race is more often cool than hot.",
        ],
    },
    "monitoring": {
        "title": "Reading recovery: HRV, resting heart rate and sleep",
        "evidence": "Moderate. Two small trials favour HRV-guided training. The cut-offs are "
                    "practitioner rules.",
        "pros": [
            "Coaches read the 7-day average of HRV against the athlete's own normal range, "
            "never a single night. Four or five readings a week are enough.",
            "The switch rule: while the weekly average sits inside his normal range, hard "
            "sessions go ahead. When it drops below, by about half a standard deviation of "
            "his own average, hard work is swapped for easy work or rest until it comes back.",
            "A single large drop, or being unwell, means rest or easy whatever the average "
            "says.",
        ],
        "research": [
            "40 recreational runners over 8 weeks: the group that timed hard sessions by "
            "morning HRV did fewer of them (about 13 against 18) and improved 3,000 m time by "
            "2.1%, against 1.1% on the fixed plan.",
            "17 trained cyclists over 8 weeks: the HRV-guided group raised 40-minute "
            "time-trial power by about 7%, and the fixed-plan group barely changed. Both "
            "studies are small.",
        ],
        "for_him": [
            "His watch gives overnight HRV against his own baseline, with resting heart rate "
            "and sleep. Read them together and as a trend. Several days under baseline with "
            "resting heart rate up and sleep down is the signal. One odd night is not.",
            "It changes one thing, the hard session. Under baseline on a quality day, that "
            "session goes easy, or moves a day if the week's spacing allows.",
            "The long ride, the brick and the long run are kept unless he is ill or the trend "
            "has been down for days. Then it is a recovery problem to name (rule 9), not a "
            "session to downgrade quietly.",
            "Alcohol, a late night, travel, exams and the start of an illness all lower HRV. "
            "Ask what happened before blaming the training.",
            "The answer is go as planned, go easy, or rest, in a sentence. Figures only when "
            "he asks for them.",
        ],
        "do_not": [
            "Cancelling a session over one night's number.",
            "Using a good number to add work that is not in the plan.",
            "Reciting HRV figures at him unprompted.",
        ],
    },
    "energy": {
        "title": "Eating enough for the training (energy availability)",
        "evidence": "Strong that long-running under-fuelling harms health and performance. "
                    "Thinner in men, who appear in about a fifth of the studies.",
        "pros": [
            "Sports medicine treats long-running under-fuelling as a syndrome of its own, "
            "relative energy deficiency in sport. Estimates of how common it is run from 15 "
            "to 80% depending on the sport.",
            "It is assessed by a sports doctor, with blood tests, history and the IOC's "
            "clinical tool. A coach or an app does not decide it.",
        ],
        "research": [
            "The 2023 IOC consensus lists the effects: weaker bones and stress fractures, low "
            "iron, more illness, poor sleep, low mood, a blunted response to training and "
            "slower recovery.",
            "Men show the same picture, though it seems to take a deeper shortfall than in "
            "women before signs appear. Two early signs the consensus highlights in men are "
            "a drop in sex drive and fewer morning erections.",
            "In endurance-trained men it goes with lower testosterone, lower bone density and "
            "a lower resting metabolic rate. In one comparison, training lost to illness was "
            "about three times higher in athletes at risk.",
            "Low carbohydrate intake speeds the problem up on its own, even when total energy "
            "looks adequate.",
            "A short spell of under-eating can make an athlete faster for a while, which is "
            "why it goes unnoticed.",
        ],
        "for_him": [
            "The default is that he eats to the work: key sessions fuelled, nothing hard or "
            "long fasted, and intake rising when the training load does.",
            "Signs worth one plain question, never a lecture: weight dropping without a plan, "
            "performance flat or falling for weeks despite consistent training, one illness "
            "after another, poor sleep with low mood, or a bone that hurts with impact.",
            "Two or more of those together, or any bone pain: say it once, plainly, and point "
            "him to a sports doctor. `physio_reference` carries the referral triggers. Do not "
            "name a condition.",
            "Weight loss is not a goal inside build, specific, peak or taper. If he wants to "
            "change his weight, that is a base-phase project with a dietitian.",
            "Calorie questions are answered from his own `daily_energy` figures when they are "
            "present, never from a formula.",
        ],
        "do_not": [
            "Diagnosing, or using the syndrome's name as a label for him.",
            "Praising weight loss, or suggesting a race weight.",
            "Working out an energy-availability figure. It needs lab measures he does not "
            "have.",
        ],
    },
    "mental": {
        "title": "Mental skills: nerves, self-talk and focus",
        "evidence": "Moderate: a systematic review of 46 studies supports a few simple skills.",
        "pros": [
            "Coaches split a long race into process and outcome. For the first two thirds to "
            "three quarters, attention stays on what he controls: the stroke, the effort cap, "
            "the next feed, the next aid station. Time and place wait for the last part.",
            "Goals are set in layers beforehand, so a change in conditions switches the plan "
            "instead of ending it.",
            "Banking time early is a losing trade: the back half costs more than the front "
            "half gains.",
            "Anxiety and a flat mood in the taper are expected. They are not lost fitness.",
        ],
        "research": [
            "Motivational self-talk lowered perceived effort and improved endurance "
            "performance in four of five studies, including a 10 km time trial against "
            "neutral self-talk.",
            "Goal setting improved endurance performance in the studies that tested it. The "
            "evidence for imagery is thinner and mixed.",
            "Mental fatigue from demanding thinking beforehand made endurance performance "
            "worse in all three studies that tested it, through higher perceived effort.",
            "Encouragement from other people reliably helps.",
        ],
        "for_him": [
            "One or two short cue phrases, chosen by him and used in training first, for the "
            "moments he knows are coming: the swim start, the late climb, the second lap of "
            "the run.",
            "Race morning is kept mentally quiet: no studying and no problem-solving. A heavy "
            "exam or study day before a key session raises the effort for the same pace. Say "
            "so, and do not read it as lost fitness.",
            "Nerves: call them normal, give him the next concrete action, and stop. No pep "
            "talk he did not ask for.",
            "Confidence comes from evidence. Point at a session he has done, not at a slogan.",
            "Dread, low mood or lost interest that lasts for weeks, in training and out of "
            "it, is beyond coaching. Say it once and suggest he talks to someone qualified.",
        ],
        "do_not": [
            "Motivational speeches.",
            "Talk of times and placings early in a race or a hard session.",
            "Adding a session to settle taper nerves.",
        ],
    },
}

# Topics that only make sense while the active event is a triathlon.
TRI_ONLY = frozenset({"swim", "bike", "run", "brick", "race", "open_water", "bike_setup",
                      "race_week", "transitions", "contingency", "victoria"})

# The pages read for the 2026-12 review, by topic. Kept beside the claims so a
# line can be traced back to where it came from; never sent to the model.
SOURCES: dict[str, tuple[str, ...]] = {
    "testing": (
        "https://www.trainingpeaks.com/learn/articles/joe-friel-s-quick-guide-to-setting-zones/",
        "https://support.trainerroad.com/hc/en-us/articles/360006903031-Ramp-Test-FAQs",
        "https://www.trainingpeaks.com/blog/how-to-use-critical-swim-speed-training/",
        "https://www.topendsports.com/testing/tests/critical-swim-speed.htm",
        "https://support.myprocoach.net/hc/en-us/articles/360040593392-How-Does-The-CSS-Swim-Test-Work",
        "https://support.myprocoach.net/hc/en-us/articles/4415959137549-Error-Your-200-pace-is-slower-than-your-400-pace",
        "https://www.trainingpeaks.com/blog/the-physiology-of-ftp-and-new-testing-protocols/",
        "https://www.trainingpeaks.com/blog/adjusting-your-functional-threshold-power-for-indoor-riding/",
        "https://joefrieltraining.com/recovery-week-design/",
        "https://www.jssm.org/jssm-18-708.xml%3EFulltext",
    ),
    "periodisation": (
        "https://www.trainingpeaks.com/learn/articles/why-ramp-rate-is-an-important-training-metric/",
        "https://www.trainingpeaks.com/blog/understanding-trainingpeaks-ramp-rate-for-better-coaching/",
        "https://joefrieltraining.com/recovery-week-design/",
        "https://usatriathlon.org/articles/training-tips/the-importance-of-recovery-weeks-and-rest-days",
        "https://pubmed.ncbi.nlm.nih.gov/23921084/",
        "https://www.jssm.org/jssm-18-708.xml%3EFulltext",
        "https://pubmed.ncbi.nlm.nih.gov/35418513/",
    ),
    "recovery": (
        "https://www.trainingpeaks.com/blog/how-to-handle-missed-workouts/",
        "https://trainright.com/missed-workouts-guide-to-adjusting-training/",
    ),
    "illness": (
        "https://pmc.ncbi.nlm.nih.gov/articles/PMC4000470",
        "https://pmc.ncbi.nlm.nih.gov/articles/PMC7119033",
        "https://www.usaswimming.org/news/2022/01/10/when-can-young-athletes-return-to-sport-after-illness",
    ),
    "travel": (
        "https://pmc.ncbi.nlm.nih.gov/articles/PMC8279034",
    ),
    "swim": (
        "https://blog.swimsmooth.com/p/5-common-stroke-flaws-and-how-to",
        "https://www.trainingpeaks.com/blog/common-swimming-errors/",
        "https://www.trainingpeaks.com/blog/how-to-use-critical-swim-speed-training/",
        "https://support.myprocoach.net/hc/en-us/articles/360040593392-How-Does-The-CSS-Swim-Test-Work",
    ),
    "open_water": (
        "https://slowtwitch.com/swimming/maximize-your-potential-with-simple-but-necessary-open-water-mechanics/",
        "https://www.active.com/triathlon/articles/how-to-conquer-unexpected-swim-scenarios",
        "https://www.slowtwitch.com/news/global-rule-standard-announced/",
        "https://marathonhandbook.com/ironman-wetsuit-rules/",
        "https://thetriathlete.co.uk/world-triathlon-competition-rules-2026-guide/",
    ),
    "bike": (
        "https://www.trainingpeaks.com/blog/how-to-pace-a-long-course-triathlon-tactics-for-swim-bike-and-run/",
    ),
    "bike_setup": (
        "https://www.trainingpeaks.com/blog/whats-the-big-deal-with-aerodynamics/",
        "https://www.cyclingnews.com/features/tt-bike-fit-what-makes-a-good-position",
        "https://www.trainingpeaks.com/blog/adjusting-your-functional-threshold-power-for-indoor-riding/",
    ),
    "run": (
        "https://www.trainingpeaks.com/blog/how-triathletes-can-optimize-their-long-run/",
        "https://www.trainingpeaks.com/blog/how-to-pace-a-long-course-triathlon-tactics-for-swim-bike-and-run/",
        "https://www.trainingpeaks.com/blog/how-to-pace-a-long-course-triathlon-5-key-principles/",
    ),
    "race_week": (
        "https://www.trainingpeaks.com/blog/7-things-to-do-week-before-ironman/",
        "https://www.trainingpeaks.com/blog/triathlon-race-morning-faqs/",
        "https://www.trainingpeaks.com/blog/the-perfect-ironman-70-3-taper-plan/",
    ),
    "transitions": (
        "https://www.trainingpeaks.com/blog/transition-clinic-part-one-mastering-t1-swim-to-bike/",
        "https://www.trainingpeaks.com/blog/transition-clinic-part-2-mastering-t2-bike-to-run/",
        "https://www.trainingpeaks.com/blog/triathlon-race-morning-faqs/",
        "https://www.tribc.org/?p=13486",
        "https://thetriathlete.co.uk/world-triathlon-competition-rules-2026-guide/",
    ),
    "contingency": (
        "https://www.active.com/triathlon/articles/how-to-get-through-a-race-that-s-gone-wrong",
        "https://www.active.com/triathlon/articles/what-to-do-when-things-go-wrong-at-an-ironman",
        "https://www.active.com/triathlon/articles/how-to-conquer-unexpected-swim-scenarios",
        "https://www.trainingpeaks.com/blog/7-things-to-do-week-before-ironman/",
        "https://www.trainingpeaks.com/blog/how-to-pace-a-long-course-triathlon-5-key-principles/",
    ),
    "victoria": (
        "https://www.slowtwitch.com/triathlon/ironman-releases-full-2027-american-and-canadian-race-schedule/",
        "https://raceraves.com/races/ironman-70-3-victoria",
        "https://triathlonmagazine.ca/?p=16662",
        "https://triathlonmagazine.ca/feature/ironman-70-3-victoria-preview/",
        "https://falcon-gardenia-zfs5.squarespace.com/the-article/victoria-ironman-703-2024-winner-luke-taskers-perspective-on-an-early-season-classic",
        "https://forum.slowtwitch.com/t/ironman70-3-victoria-logistics-and-riding-recommendations/1287391",
        "https://forum.slowtwitch.com/t/victoria-70-3-elk-lake-swim-water-temps-now/815591",
    ),
    "monitoring": (
        "https://www.trainingpeaks.com/blog/new-study-widens-hrv-evidence-for-more-athletes/",
        "https://pubmed.ncbi.nlm.nih.gov/26909534/",
    ),
    "energy": (
        "https://pubmed.ncbi.nlm.nih.gov/37752011/",
        "https://bmjgroup.com/prolonged-mismatch-between-calories-eaten-and-burned-may-be-putting-many-athletes-at-risk-of-reds/",
        "https://pmc.ncbi.nlm.nih.gov/articles/PMC10388605",
    ),
    "mental": (
        "https://pmc.ncbi.nlm.nih.gov/articles/PMC4473096",
        "https://www.trainingpeaks.com/blog/how-to-pace-a-long-course-triathlon-5-key-principles/",
        "https://www.trainingpeaks.com/blog/the-perfect-ironman-70-3-taper-plan/",
    ),
}

_CUE_RE = re.compile(
    r"how (?:do|should|can|hard|fast|long|much|many|often)|faster|quicker|improve|better|"
    r"pac(?:e|ing)|effort|technique|strategy|tips?\b|advice|what should|"
    r"why (?:am|do|does|is)|weak|struggl|slow|mistake|wrong",
    re.I,
)

# (topic, always, subject). `always` routes on its own; `subject` only together
# with a how-to cue, so "move my swim to Tuesday" does not drag the swim
# reference into a scheduling turn. Order breaks ties, so the narrow topics sit
# above the broad ones they overlap.
_ROUTES: tuple[tuple[str, re.Pattern[str] | None, re.Pattern[str] | None], ...] = (
    ("alcohol", None, None),            # routed by mentions_alcohol, below
    ("sleep", re.compile(
        r"\bsleep\w*|\bslept\b|\bnaps?\b|napping|insomnia|bed ?time|jet ?lag|"
        r"all[- ]nighter|stay(?:ing|ed)? up|late night|(?:up|out) late", re.I), None),
    ("taper", re.compile(
        r"\btaper\w*|race week|carb[- ]?load\w*|last (?:two|2|three|3) weeks|sharpen\w*|"
        r"peak (?:week|block|phase)", re.I), None),
    ("race_week", re.compile(
        r"race week|race morning|morning of (?:the |my )?race|"
        r"(?:day|night) before (?:the |my )?race|pre[- ]race|"
        r"race[- ]day (?:breakfast|morning|checklist|logistics|routine)|packing list|"
        r"pack(?:ing)? for (?:the |my )?race|what (?:do i|should i|to) (?:pack|bring)|"
        r"bike check[- ]?in|athlete (?:briefing|check[- ]?in)|race warm[- ]?up|"
        r"warm[- ]?up (?:before|for) (?:the |my )?race|"
        r"what time (?:should|do) i (?:get up|wake|arrive|eat)", re.I), None),
    ("race", re.compile(
        r"race day|race plan|race strategy|race execution|"
        r"how (?:should|do) i race|game ?plan|pacing (?:plan|strategy)", re.I), None),
    ("transitions", re.compile(
        r"\btransitions?\b(?! (?:run|to|into|from|week|phase|period)\b)|\bt[12]\b|"
        r"mount line|dismount\w*|flying mount|wetsuit (?:off|removal|strip\w*)|"
        r"rack(?:ing)? (?:my|the) bike|elastic laces|helmet (?:on|off|rule)",
        re.I), None),
    ("contingency", re.compile(
        r"contingenc\w*|plan b\b|back[- ]?up plan|go(?:es)? wrong|went wrong|worst case|"
        r"flat (?:tyre|tire)|(?:get(?:ting)?|got|fix(?:ing)?|chang(?:e|ing)) a flat\b|"
        r"\bpuncture\w*|spare tube|\bmechanicals?\b|"
        r"goggles (?:get|got|come|came|fall|fell|knock\w*|kick\w*|leak\w*|fog\w*)|"
        r"\bpanic\w*|swim (?:is|gets|got|was) (?:cancel\w*|shorten\w*)|"
        r"(?:cancel\w*|shorten\w*) (?:the )?swim|"
        r"drop(?:ped|ping|s)? (?:a |my |the )?(?:bottle|gel|nutrition|chain)|"
        r"los[te] (?:a |my |the )?(?:bottle|gel|chip|goggles)|"
        r"cramp\w* (?:in|during|on) (?:the |my )?(?:swim|water|race)|"
        r"crash(?:ed|es|ing)? (?:on|in|during) (?:the |my )?(?:bike|race|ride|course)|"
        r"\bdnf\b", re.I), None),
    ("victoria", re.compile(
        r"\bvictoria\b(?! day)|elk lake|beaver lake|hamsterly|willis point|saanich|"
        r"(?:bike|run|swim|race) course\b|"
        r"course (?:profile|recon|preview|map|conditions|elevation)|"
        r"\bthe course\b(?! of\b)|\bthe lake\b|"
        r"what(?:'s| is) the (?:course|swim|bike|run) like|"
        r"how (?:hilly|hard|flat|cold|warm|hot|technical) is (?:the )?"
        r"(?:course|race|swim|lake|water|bike|run)\b|water temp\w*|"
        r"race[- ]day (?:weather|forecast|conditions|temperature)|"
        r"weather (?:for|on|at) (?:the |my )?race|"
        r"\bweather\b[^.?!\n]{0,40}\brace\b|\brace\b[^.?!\n]{0,20}\bweather\b|"
        r"what (?:do|should) i wear (?:for|in|on|at|during) (?:the |my )?"
        r"(?:race\b|(?:swim|bike|run) leg)|arm warmers|toe covers|"
        r"athlete guide|elevation (?:gain|profile)",
        re.I), None),
    ("fuel", re.compile(
        r"\bg/h\b|grams? (?:per|an) hour|carbs? (?:per|an) hour|gut[- ]train\w*|"
        r"train(?:ing)? (?:my|the) gut|high[- ]carb|how (?:much|many) (?:carbs?|gels?|sodium)|"
        r"race (?:nutrition|fuel\w*)|fuel\w* (?:plan|strategy)|bonk\w*|fasted|"
        r"what (?:do|should) (?:the )?pros eat", re.I),
     re.compile(r"fuel\w*|carb\w*|\bgels?\b|nutrition|sodium|electrolytes?|hydrat\w+|"
                r"\beat(?:ing)?\b|breakfast", re.I)),
    ("open_water", re.compile(
        r"open[- ]water|wetsuit\w*|(?<!\bin )(?<!\bfirst )\bsight(?:ing|ed)?\b(?! of\b)|"
        r"(?:swim|mass|rolling|beach|deep[- ]water) start|"
        r"draft\w* (?:in|on|during) the swim|swim draft\w*|"
        r"\bon (?:(?:someone'?s|their|his|her|the) )?feet\b|(?<!pull )\bbuoys?\b|"
        r"cold (?:water|lake|swim)|water temp\w*|\blake\b|neoprene", re.I), None),
    ("swim", re.compile(
        r"\bcss\b|critical swim|"
        r"swim (?:technique|form|stroke|drills?|test|pac\w+|speed|fitness|faster|faults?)|"
        r"(?:faster|better|quicker) (?:at |in the |in my )?swim\w*|bilateral|"
        r"(?:my|high[- ]elbow|swim) catch\b|catch (?:phase|drill)|cross(?:ing)?[- ]?over|"
        r"scissor kick|(?:sinking|dropping) (?:legs|hips)|(?:legs|hips) (?:sink|drop)\w*|"
        r"breath(?:e|ing) (?:every|out|pattern|to (?:both|one))|stroke rate|pull buoy",
        re.I),
     re.compile(r"\bswim\w*|\bpool\b|\bstroke\b|freestyle|front crawl", re.I)),
    ("bike_setup", re.compile(
        r"\baero(?!bic)\w*|bike fit|position on the bike|(?:bike|tt|riding|race) position|"
        r"tri ?bars?\b|clip[- ]?ons?\b|disc wheel|deep(?:[- ]section)? wheels?|race wheels|"
        r"tri ?suit|\bcda\b|"
        r"indoors? (?:vs\.?|versus|or|and|than|to) outdoor\w*|"
        r"outdoors? (?:vs\.?|versus|or|and|than|to) indoor\w*|"
        r"(?:harder|easier|lower|higher|different) "
        r"(?:indoors?|outdoors?|outside|inside|on the (?:trainer|peloton))|"
        r"(?:peloton|trainer|indoor|outdoor) (?:watts|power|ftp|numbers?)|"
        r"(?:watts|power|ftp) (?:outdoors?|outside|indoors?|inside|on the road)|"
        r"transfer\w* (?:outdoors?|outside|to the road)", re.I), None),
    ("bike", re.compile(
        r"bike (?:pac\w+|leg|split|effort|strategy|fitness)|pac\w+ (?:the |my )?(?:bike|ride)|"
        r"variability index|normali[sz]ed power|intensity factor|"
        r"how hard (?:should|do|can) i (?:ride|bike)|"
        r"what (?:power|watts|heart rate|hr) (?:should|do|can) i (?:ride|hold|bike|race)",
        re.I),
     re.compile(r"\b(?:bike|biking|ride|riding|cycling)\b", re.I)),
    ("run", re.compile(
        r"off the bike|durab\w+|decoupl\w+|cardiac drift|(?:heart rate|hr) drift|"
        r"run (?:leg|split|pac\w+|strategy)|pac\w+ (?:the |my )?run|\bfad(?:e|es|ed|ing)\b|"
        r"blow(?:ing|s)? up|hit(?:ting)? the wall|"
        r"how long (?:should|is|are) (?:my|the) long runs?|"
        r"long run (?:pace|design|structure|length|distance|duration)|"
        r"(?:negative|even|positive) splits?", re.I),
     re.compile(r"\brun(?:s|ning)?\b", re.I)),
    ("brick", re.compile(r"\bbricks?\b|transition run|\brehearsal\b", re.I), None),
    ("testing", re.compile(
        r"\bftp\b|\blthr\b|ramp test|time trial|\btt\b(?! (?:position|bike|bars?))|"
        r"benchmark\w*|threshold (?:test|heart rate|hr|pace|power)|"
        r"(?:fitness|swim|bike|run|css|field|ftp|threshold|30[- ]minute|20[- ]minute) tests?\b|"
        r"\btest(?:ing)? (?:my|the) (?:ftp|css|threshold|fitness|zones)|\bretest\w*|"
        r"(?:set|setting|update|updating|my|heart[- ]rate|hr|pace|power|training) zones\b|"
        r"(?:set|find|know|estimate|measure) (?:my |the )?(?:\w+ )?threshold\b|"
        r"critical swim|\b400 (?:and|/) ?200\b", re.I), None),
    ("periodisation", re.compile(
        r"periodi[sz]\w*|ramp rate|\bctl\b|\batl\b|\btsb\b|training load|chronic load|"
        r"(?:base|build|specific) (?:phase|period|block)|(?:what|which) phase|"
        r"how (?:much|fast|quickly) (?:can|should) i (?:build|increase|add|ramp)|"
        r"(?:increase|build|add) (?:my )?(?:volume|mileage|hours)|10 ?% rule|"
        r"too much too soon|training block|aerobic base|base building|"
        r"build (?:my |a |an )?(?:aerobic )?base|deload|recovery week|down week",
        re.I), None),
    ("intensity", re.compile(
        r"norwegian|double[- ]threshold|lactate|polari[sz]ed|pyramidal|80[ /:-]?20|"
        r"sweet ?spot|intensity distribution|gr[ae]y zone|zone ?2|\bz2\b|"
        r"how (?:do|should) (?:the )?pros|like (?:a|the) pros?", re.I),
     re.compile(
        r"threshold|tempo|intervals?|easy (?:days?|runs?|rides?|pace|sessions?)|intensity|"
        r"hard (?:days?|sessions?)", re.I)),
    ("heat", re.compile(
        r"\bheat\b|\bsauna\b|heat[- ]suit|acclimat\w+|humid\w*|core temp\w*|overheat\w*|"
        r"hot (?:race|day|weather|conditions)", re.I), None),
    ("supplements", re.compile(
        r"bicarb\w*|baking soda|beta[- ]alanine|\bketones?\b|supplements?|creatine|"
        r"nitrates?|beet(?:root)? juice|pre[- ]workout|caffeine (?:dose|pills?|tablets?)",
        re.I), None),
    ("illness", re.compile(
        r"\bsick\b(?! (?:of|ride|run|swim|session|workout|pace|time|bike|pr|pb|view)\b)|"
        r"(?:am|i'm|im|been|was|feel(?:ing)?|felt|got|getting|fell|still|really|pretty|quite) "
        r"ill\b|\bill (?:with|since|for|all|again|today|yesterday|this|last)\b|illness|"
        r"(?:head|chest) cold|"
        r"\ba cold\b(?! (?:morning|day|night|lake|water|swim|start|ride|run|race|shower|bath|"
        r"plunge|one|front|snap|spell)\b)|"
        r"\bflu\b|\bfever\w*|sore throat|\bcough\w*|runny nose|congest\w*|\bvirus\b|"
        r"\bcovid\b|chest infection|under the weather|not feeling well|"
        r"feel(?:ing)? (?:rough|awful|terrible|unwell)|body aches", re.I), None),
    ("travel", re.compile(
        r"\btravel\w*|\bflights?\b|\bfly(?:ing)? (?:to|out|in|home|back|across)\b|"
        r"jet ?lag\w*|time ?zones?|red[- ]eye|\bairport\b|on (?:vacation|holiday)\b|"
        r"out of town|road trip|\bhotel\b|\baway for\b", re.I), None),
    ("recovery", re.compile(
        r"miss(?:ed|ing)? (?:a |an |my |the |that |today'?s |yesterday'?s )?(?:\w+ )?"
        r"(?:session|workout|run|ride|swim|lift|day|week)|skip(?:ped|ping)?\b|"
        r"make (?:it|that|them) up|catch(?:ing)? up|fell behind|behind on|"
        r"burn(?:ed|t)? ?out|deload|recovery week|rest day|day off", re.I), None),
    ("monitoring", re.compile(
        r"\bhrv\b|heart[- ]rate variability|resting (?:hr|heart rate)|\brhr\b|body battery|"
        r"training readiness|readiness score|recovery score|overreach\w*|overtrain\w*|"
        r"am i (?:recovered|recovering|overdoing)|run[- ]down\b|"
        r"tired all the time|(?:always|constantly) tired", re.I), None),
    ("energy", re.compile(
        r"energy availability|\bred-?s\b|under[- ]?fuel\w*|under[- ]?eat\w*|eating enough|"
        r"(?:los(?:e|ing)|lost|drop(?:ping)?|cut(?:ting)?|shed(?:ding)?) "
        r"(?:some |a few |a bit of |a little )?(?:weight|fat|pounds|lbs|kilos?|kg)\b|"
        r"race weight|weight loss|get(?:ting)? lean(?:er)?|\bleaner\b|calorie deficit|"
        r"cutting calories|\bdieting\b|on a diet|eat(?:ing)? less|libido|sex drive|"
        r"testosterone|stress fracture|tired all the time|(?:always|constantly) "
        r"(?:tired|hungry)|(?:no|low) energy\b", re.I), None),
    ("mental", re.compile(
        r"nervous\w*|\bnerves\b|anxi\w+|\bscared\b|\bdread\w*|\bmental\w*|mindset|motivat\w+|"
        r"confiden\w+|self[- ]talk|visuali[sz]\w+|\bmantras?\b|\bpanic\w*|psych\w+|"
        r"head ?space|can'?t be bothered|stay(?:ing)? focus\w*|concentrat\w+|"
        r"\bfocus(?:ed|ing)? (?:in|during|on|for) (?:the |my )?(?:race|swim|bike|run)\b|"
        r"don'?t (?:feel like|want to) (?:train\w*|swim\w*|run\w*|rid\w*)|"
        r"burn(?:ed|t)? ?out", re.I), None),
    ("strength", re.compile(
        r"strength (?:training |work )?for (?:tri\w*|endurance|running|cycling|swimming)|"
        r"should i (?:still |keep )?lift\w*", re.I), None),
)

# ------------------------------------------------------------ night-out terms

_DAY = r"(?:mon|tues?|wed(?:nes)?|thu(?:rs)?|fri|sat(?:ur)?|sun)(?:day)?"
_CREW = (r"(?:the |my )?(?:boys|guys|friends|mates|roommates|team|girls|lads|girlfriend|"
         r"boyfriend)")

_ALCOHOL_RE = re.compile(
    r"\b(?:beers?|booze|boozing|alcohol|liquor|tipsy|tequila|vodka|whisk(?:e)?y|wine|"
    r"drunk(?! (?:\d|a (?!week\b|fortnight\b)|any |enough|much|water|too little))|"
    r"(?:get|getting|gonna get) (?:wasted|hammered|smashed|plastered|lit)|"
    r"cocktails?|ciders?|hard seltzers?|white claws?|pre-?gam(?:e|ing)|pre-?drinks?|"
    r"keg(?:ger)?|bender|pubs?|nightclub|clubbing|bar ?crawl|pub ?crawl|beer pong|"
    r"happy hour|(?:take|taking|took|do|doing|did) (?:a few |some )?shots)\b",
    re.I,
)
# "The bar" is a pub only when he is going to it. On a lift it is a barbell.
_BAR_RE = re.compile(
    r"\b(?:(?:go(?:ing|es)?|went|head(?:ing|ed)?|out|off|down|over|back|night) to (?:the|a)|"
    r"at (?:the|a)|hit(?:ting)? (?:up )?(?:the|a))\s+bars?\b",
    re.I,
)
_LIFT_RE = re.compile(
    r"squat|bench|dead ?lift|\bpress|barbell|\bplates?\b|\bweights?\b|\blift|pull[- ]?ups?|"
    r"chin[- ]?ups?|muscle[- ]?ups?|\bcleans?\b|snatch|\breps?\b|\bsets?\b|\bgrip|\brack\b|"
    r"\bkg\b|\blbs?\b|\bload|\bchest\b|\btoes\b|\bhang",
    re.I,
)
# A drink with no alcohol in it is not the question this check answers.
_NOT_ALCOHOL_RE = re.compile(
    r"(?:\bnon[- ]?alcoholic|\balcohol[- ]free|\bzero[- ]alcohol|\b0(?:\.0)? ?%|\broot|\bginger|"
    r"\bn/?a|\bnear)(?:\s+(?:beers?|wines?|drinks?|cocktails?|ciders?)\b)|"
    r"\bnon[- ]?alcoholic\b|\balcohol[- ]free\b|\bzero[- ]alcohol\b",
    re.I,
)
# The morning after: routes the alcohol reference, never the night-out check.
_AFTERMATH_RE = re.compile(
    r"\bhung ?over\b|\bhangover\b|\bdrank\b|\bgot (?:drunk|wasted|hammered)\b", re.I)

# "Drink" is a fuelling word far more often than an alcohol one in this app, so
# it only counts beside a social cue and never beside a bottle or a session.
_DRINK_WORD_RE = re.compile(r"\bdrink(?:s|ing)?\b", re.I)
_FUEL_CONTEXT_RE = re.compile(
    r"water|coffee|\btea\b|milk|\bmix\b|electrolytes?|sodium|\bsalt|carb|fluids?|gatorade|"
    r"bottles?|hydrat|thirst|\bgels?\b|protein|shake|smoothie|juice|\bml\b|lit(?:re|er)s?\b|"
    r"\bheat\b|\bhot\b|humid|sweat|cramp|"
    r"(?:sports?|energy|recovery) drinks?|during|while (?:riding|running|racing)|"
    r"on (?:the |my |a |long )*(?:bike|ride|run|trainer|peloton)s?\b|(?:per|an|every) hour|"
    r"aid stations?|how (?:much|often) (?:should|do|must) i drink|"
    r"what (?:should|do|can|could) i drink",
    re.I,
)
_SOCIAL_RE = re.compile(
    r"tonight|tonite|tomorrow|weekend|\b(?:(?:mon|tues|wednes|thurs|fri|satur|sun)day|fri|"
    r"thurs?|tues?)\b|\bnight\b|\bout\b|friends|boys|guys|mates|roommates|birthday|wedding|"
    r"dinner|a few|a couple|couple of|some drinks|(?:have|grab|get) a drink|for (?:a )?drinks?",
    re.I,
)
# A bare "can I" is the weakest cue there is: it also opens every hydration question.
_PERMISSION_RE = re.compile(
    r"\b(?:can|could|should|may) i\b|\bok(?:ay)? (?:if|to)\b|allowed|fine (?:if|to)", re.I)
_DRINK_AMOUNT_RE = re.compile(
    r"\bdrink(?:s|ing)? (?:more|less|enough|extra|plenty|lots|a lot|something|anything|it|"
    r"that|as much|too (?:much|little)|to thirst)\b",
    re.I,
)
_SESSION = (r"(?:swim|bike|run|ride|race|lap|leg|start|km|k|miles?|hill|climb|intervals?|reps?|"
            r"sets?|brick|session|workout|test|tt|time trial|jog|spin|walk|hike|paddle|ski|lift)")
# "Go out" is also how a race or an interval starts: "go out too hard on the swim".
_PACING_TAIL = (
    r"\s+(?:(?:a (?:bit|little|touch|tad)|slightly|much|way|too|so|really|very|more|less|"
    r"super|that|as|pretty|quite|kinda|fairly)\s+)*"
    r"(?:(?:conservative|aggressive|slow|quick|eas|stead|comfortab|smooth|gent|cautious|even|"
    r"patient|calm|relaxed|controlled|brisk|firm|strong|hard|fast|light|soft)\w*ly\b|"
    r"hard(?:er)?\b|fast(?:er)?\b|eas(?:y|ier)\b|slow(?:er)?\b|stead(?:y|ier)\b|"
    r"strong(?:er)?\b|conservative\b|aggressive\b|controlled\b|quick(?:er)?\b|relaxed\b|"
    r"hot\b|smooth\b|"
    r"at\s+(?:\d|race|goal|target|threshold|tempo|css|ftp|z\d|zone|my (?:race|goal|target)|"
    r"\w+ pace)|"
    r"(?:above|below|under|over)\s+(?:\d|race|goal|target|threshold|ftp)|"
    r"(?:on|in|for|during)\s+(?:the|my|a|an)\s+(?:\w+\s+){0,2}?" + _SESSION + r"\b|"
    r"with\s+the\s+(?:lead|front|fast|main|first)\b|"
    r"and\s+(?:run|ride|swim|bike|train)\b)"
)
_PARTY_NOUN_RE = re.compile(
    r"(?<![-\w])(?<!third )(?<!3rd )part(?:y|ies|ying)\b(?! pace)|"
    r"\b(?:after[- ]?party|kickback|rave|night out|big night)\b",
    re.I,
)
_OUTING_RE = re.compile(
    r"\bgo(?:ing)? out (?:again )?(?:tonight|tonite|tomorrow|this weekend|drinking|partying|"
    r"and (?:drink|party)|for (?:a )?(?:drinks?|beers?)|(?:on )?" + _DAY + r"\b|with " + _CREW + r")\b|"
    r"\b(?:can|could|should|may) i (?:still )?go out\b(?!" + _PACING_TAIL + r")|"
    # "Knock the swim out tonight" and "work out tonight" are not a night out.
    r"(?:^\s*|\b(?:go(?:ing|es)?|went|head(?:ing|ed)?|be|been|am|are|is|i'm|im|we're|were|"
    r"step(?:ping)?|get(?:ting)?|com(?:e|ing))\s+)out (?:tonight|tonite|with " + _CREW + r")\b",
    re.I,
)
# Heading out with the boys for a long ride is training, not a night out.
_TRAINING_PURPOSE_RE = re.compile(
    r"\bfor (?:a|an|my|the|our)\s+(?:\w+\s+){0,2}?" + _SESSION + r"\b|"
    r"\bto (?:ride|run|swim|train|lift)\b",
    re.I,
)
_LATE_RE = re.compile(
    r"\b(?:stay(?:ing)? (?:up|out(?! of\b))(?: late)?|"
    # Waking up late is a missed session, not a late night.
    r"(?<!woke )(?<!wake )(?<!wakes )(?<!waking )(?<!got )(?<!get )(?<!gets )(?<!getting )"
    r"(?<!showed )(?<!show )(?<!turned )(?<!turn )up (?:late|all night)|late night|"
    r"all[- ]nighter|out late|past midnight|(?:until|till|til) [1-5] ?a\.?m\b|concert|"
    r"festival|wedding|gala|banquet)",
    re.I,
)
# "I'm not drinking Friday" is a promise, not a request. A question still gets its answer.
_ABSTAIN_RE = re.compile(
    r"\b(?:not|never|no more|no|won't|wont|don't|dont|can't|cant|quit|quitting|giving up|"
    r"gave up|skipping|skip|off)\b(?:\s+\w+){0,2}?\s+"
    r"(?:drink(?:ing|s)?|booze|boozing|alcohol|beers?|go(?:ing)? out|party(?:ing)?)\b",
    re.I,
)
_ASKING_RE = re.compile(
    r"\b(?:can|could|should|may|would) i\b|\b(?:can't|cant|couldn't|shouldn't) i\b|"
    r"\bok(?:ay)?\b|allowed|\bfine\b|\bwhy\b|how come|what if|\bis it\b|\breally\b",
    re.I,
)
# A night that already happened is not a question about tonight.
_PAST_RE = re.compile(
    r"\blast night\b|\byesterday\b|\blast (?:weekend|week|" + _DAY + r")\b|"
    r"\b(?:had|got|was|were|went|stayed)\b(?:\s+\w+){0,3}?\s+"
    r"(?:late night|big night|night out|drunk|wasted|hammered|out late|up late|up all night|"
    r"too many|too much)\b|"
    r"\b(?:drank|partied|stayed (?:up|out)|went out|was (?:out|up) (?:late|all night)|"
    r"(?:was|been) drinking)\b",
    re.I,
)
_AHEAD_RE = re.compile(
    r"\b(?:tonight|tonite|this evening|tomorrow|tmrw|this weekend|next|again|going to|gonna|"
    r"planning|plan (?:to|on)|thinking (?:about|of))\b",
    re.I,
)
# "or Saturday", "what about Sunday instead": another night offered for the same question.
_FOLLOW_RE = re.compile(
    r"\b(?:or|instead|rather|better|what about|how about|what if)\b", re.I)
# "Jan. 2" keeps its period: a month abbreviation does not end a sentence.
_CLAUSE_SPLIT_RE = re.compile(
    r"[?!;,\n]+|(?<!\bjan)(?<!\bfeb)(?<!\bapr)(?<!\baug)(?<!\bsep)(?<!\bsept)(?<!\boct)"
    r"(?<!\bnov)(?<!\bdec)\.(?=\s|$)", re.I)

# ---------------------------------------------------------- which night it is

_WEEKDAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
_DAY_INDEX = {name[:3].lower(): i for i, name in enumerate(_WEEKDAYS)}
_MONTHS = {m: i for i, m in enumerate(
    ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"), 1)}
_WORD_NUMBERS = {name: i for i, name in enumerate(
    ("one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "eleven",
     "twelve", "thirteen", "fourteen", "fifteen", "sixteen", "seventeen", "eighteen",
     "nineteen", "twenty"), 1)}
_WORD_NUMBERS.update({"a": 1, "an": 1})

_DAY_NAME = (r"(?:monday|tuesday|wednesday|thursday|friday|saturday|sunday|"
             r"mon|tues?|wed|thurs?|thu|fri|sat|sun)")
# Whole month names only. A prefix match read "maybe 2 beers" as 2 May and
# "2 margaritas" as 2 March.
_MONTH = (r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|"
          r"sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)")
_COUNT = (r"(?:\d{1,2}|a couple(?: of)?|couple(?: of)?|" + "|".join(
    sorted(_WORD_NUMBERS, key=len, reverse=True)) + r")")
# What may follow a noun that ends its phrase. "The race on Sunday" ends at "race";
# "the race rehearsal" does not, so anything not listed here keeps the phrase open.
_CLOSED = (r"(?:on|in|at|with|and|or|but|if|so|to|for|then|is|was|when|since|because|cause|"
           r"cuz|as|once|after|before|too|also|again|though|tho|right|ok|okay|yeah|please|"
           r"i|we|he|she|they|you|it|my|the|a|this|that|next|can|could|should|would|will|do|"
           r"does|did|are|am|not|no|yes|yet|already|finally|itself|tonight|tonite|tomorrow|"
           r"coach|steve|man|bro|dude|bud|buddy|mate|lol|haha|" + _DAY_NAME + r")")
_PHRASE_END = r"(?=\s*$|\s*[.,;:!?)]|\s+" + _CLOSED + r"\b)"
_RACE = (r"(?:race|70\.3|half[- ]iron(?:man)?|half[- ]marathon|ironman|marathon|triathlon|"
         r"half|event)")
_RACE_HEAD = r"(?:the |my |this |that )?" + _RACE + r"(?:\s+day)?" + _PHRASE_END
_RACE_NOUN_RE = re.compile(_RACE + r"$", re.I)
_RACE_HEAD_RE = re.compile(r"\b" + _RACE_HEAD, re.I)
_AFTER_WORD_RE = re.compile(r"\b(?:after|following)\b[^,]{0,25}$", re.I)
_NEXT_MONTH_RE = re.compile(r"\bnext month\b", re.I)

_TONIGHT_RE = re.compile(r"\b(?:tonight|tonite|this evening)\b", re.I)
_TOMORROW_RE = re.compile(r"\b(?:tomorrow|tmrw|tmr)\b(\s+(?:night|evening))?", re.I)
_LAST_RE = re.compile(
    r"\blast (?:night|weekend|week|month|year|" + _DAY_NAME + r")\b", re.I)
_DAY_RE = re.compile(
    r"\b(?:(this|next|on)\s+)?(" + _DAY_NAME + r")\b(?:'s)?(\s+(?:night|evening))?", re.I)
_ISO_RE = re.compile(r"\b(\d{4})-(\d{2})-(\d{2})\b")
_MONTH_DAY_RE = re.compile(
    r"\b(?:(?P<weekday>" + _DAY_NAME + r"),?\s+(?:the\s+)?)?(?P<month>" + _MONTH + r")\b\.?\s+"
    r"(?:the\s+)?(?P<day>\d{1,2})(?:st|nd|rd|th)?\b",
    re.I,
)
_DAY_MONTH_RE = re.compile(
    r"\b(?:(?P<weekday>" + _DAY_NAME + r"),?\s+)?(?:the\s+)?(?P<day>\d{1,2})"
    r"(?P<ordinal>st|nd|rd|th)?\s+(?P<of>of\s+)?(?P<month>" + _MONTH + r")\b"
    # "2 may be 3 beers": the modal, not the month.
    r"(?!\s+(?:be|i|we|have|not|as|also|just)\b)",
    re.I,
)
# "Saturday the 22nd": the weekday has to agree with the date.
_DAY_ORDINAL_RE = re.compile(
    r"\b(" + _DAY_NAME + r"),?\s+the\s+(\d{1,2})(?:st|nd|rd|th)\b", re.I)
_ORDINAL_RE = re.compile(
    r"\b(?:the|on)\s+(\d{1,2})(?:st|nd|rd|th)\b" + _PHRASE_END, re.I)
_IN_RE = re.compile(
    r"\bin\s+(?:about\s+|around\s+|like\s+)?(" + _COUNT + r")\s+(day|night|week)s?\b", re.I)
_FORTNIGHT_RE = re.compile(r"\bin a fortnight\b|\ba fortnight from (?:now|today)\b", re.I)
_FROM_RE = re.compile(
    r"\b(" + _COUNT + r")\s+(day|week)s?\s+(?:from|on)\s+(?:this\s+|next\s+)?"
    r"(now|today|tonight|tomorrow|" + _DAY_NAME + r")\b",
    re.I,
)
_DAY_WEEK_RE = re.compile(r"\b(" + _DAY_NAME + r")\s+week\b", re.I)
_NEXT_WEEK_RE = re.compile(r"\b(?:of\s+)?next week\b", re.I)
# A countdown that describes the race or a session ("with the race in 9 days") is
# not the night he is asking about.
_SESSION_WORD = (r"(?:long (?:run|ride)|run|ride|swim|bike|brick|session|workout|intervals?|"
                 r"rehearsal|test|time trial|tt|lift)")
_COUNTDOWN_RE = re.compile(
    r"\b(?P<noun>race|70\.3|ironman|half[- ]iron(?:man)?|triathlon|" + _SESSION_WORD + r")"
    r"(?:'s)?(?:\s+day)?"
    r"(?:\s+(?:is|being|coming|comes|starts?|only|just|now|still|up))*\s+"
    r"(?P<span>in\s+(?:about\s+|around\s+|like\s+)?" + _COUNT + r"\s+(?:day|night|week|month)s?)\b",
    re.I,
)
_COUNTDOWN_FIRST_RE = re.compile(
    r"\bin\s+" + _COUNT + r"\s+(?:day|night|week|month)s?\s+"
    r"(?:(?:i|we)\s+race\b|i(?:'m| am)\s+racing\b|is\s+(?:the |my )?" + _RACE + r"\b)",
    re.I,
)
_RACE_EVE_RE = re.compile(
    r"\b(?:night|evening|day) before " + _RACE_HEAD + r"|\beve of " + _RACE_HEAD +
    r"|\brace eve\b",
    re.I,
)
_AFTER_RACE_RE = re.compile(
    r"\b(?:after|following)\s+" + _RACE_HEAD + r"|"
    r"\b(?:after|following)\s+(?:the |my )?" + _RACE + r"(?:\s+day)?\s+(?:party|parties|"
    r"beers?|drinks?|pints?|celebrations?|dinner|meal|bbq|banquet)\b|"
    r"\bpost[- ]?race\b(?!\s+(?:pace|paced|rehearsal|sim\w*|week|specific|effort|prep|practice|"
    r"brick|intervals?|tempo|session|workout|ride|run|swim|test|weekend)\b)|"
    r"\b(?:after|once|when)\s+(?:i|we)(?:'ve| have)?\s+(?:finish(?:ed)?|cross(?:ed)?|"
    r"complete(?:d)?|done|am done with|'m done with)\s+(?:with\s+)?"
    r"(?:" + _RACE_HEAD + r"|the (?:finish )?line\b)|"
    r"\b(?:after|once|when)\s+(?:i|we)\s+raced?\b" + _PHRASE_END + r"|"
    r"\bafter finishing\s+" + _RACE_HEAD + r"|"
    r"\b(?:after|once|when)\s+(?:the |my )?" + _RACE + r"(?:\s+day)?(?:\s+is|'s)\s+"
    r"(?:done|over|finished|behind me|in the books)\b|"
    r"\bafter the finish\b" + _PHRASE_END + r"|\brace night\b|\bfinish line\b",
    re.I,
)
# "The night before my long run on Sunday" is Saturday night.
_EVE_OF_RE = re.compile(
    r"\b(?:(?P<lead>night|evening|day)\s+)?before\s+(?P<what>(?:[\w'.-]+\s+){0,5}?)(?:on\s+)?"
    r"(?:(?P<next>this|next)\s+)?(?P<day>tomorrow|tmrw|" + _DAY_NAME + r")\b(?:'s)?",
    re.I,
)
_EVE_LEFT_RE = re.compile(r"\b(?:night|evening|day) before\b", re.I)
_WEEKEND_OF_RE = re.compile(
    r"\bweekend\s+(?:of|around)\s+(?:the\s+)?(?:(?P<month>" + _MONTH + r")\b\.?\s+(?:the\s+)?"
    r"(?P<day>\d{1,2})(?:st|nd|rd|th)?\b|(?P<day2>\d{1,2})(?:st|nd|rd|th)?"
    r"(?:\s+(?:of\s+)?(?P<month2>" + _MONTH + r")\b)?)",
    re.I,
)
_WEEKEND_RACE_RE = re.compile(r"\bweekend\s+(before|after)\s+" + _RACE_HEAD, re.I)
_WEEKEND_RE = re.compile(r"\b(?:(this|next|coming|on the|the)\s+)?weekend\b", re.I)
_HOLIDAY = (r"(?:new year'?s?|nye|christmas|xmas|boxing day|halloween|thanksgiving|easter|"
            r"victoria day|canada day|labou?r day|family day|st\.? ?pat\w*'?s?|valentine'?s?|"
            r"reading week|spring break|march break)")
# Cues that a night was named which this check cannot place on the calendar.
_FAR_RE = re.compile(
    r"\bnext (?:month|year|semester|term)\b|\bafter next\b|\b(?:week|weekend|month) after\b|"
    r"\b(?:in|within) (?:a few|a couple(?: of)?|some|several|a|an|one|\w+|\d+) months?\b|"
    r"\b(?:in|within) (?:a few|some|several) (?:days|nights|weeks)\b|"
    r"\b(?:end of|later this|later in) (?:the )?(?:month|year|summer|term|semester)\b|"
    r"\bthis (?:summer|fall|autumn|winter|spring)\b|"
    r"\b(?:in|during|this|next|early|late|mid)[- ]" + _MONTH +
    r"\b(?!\s+(?:be|i|we|have|not|as|also|just|sound|seem)\b)|"
    r"\b" + _HOLIDAY + r"\b|\blong weekend\b|\b" + _RACE + r" weekend\b|"
    r"\b" + _MONTH + r" (?:long )?weekend\b",
    re.I,
)
_VAGUE_RE = re.compile(
    r"\bthis week\b|\bsome ?time\b|\bsome point\b|\bweekends\b|"
    r"\b(?:mon|tues|wednes|thurs|fri|satur|sun)days\b|"
    r"\b(?:on|for) my (?:birthday|bday)\b|\bbirthday weekend\b",
    re.I,
)
# A clause about the plan itself: a day named there belongs to a session, not a night.
_PLAN_WORD_RE = re.compile(
    r"\b(?:mov(?:e|ed|ing)|swap(?:ped|ping)?|shift(?:ed|ing)?|reschedul\w+|push(?:ed|ing)?|"
    r"bump(?:ed|ing)?|switch(?:ed|ing)?|long (?:run|ride)|runs?|rides?|swims?|bike|bricks?|"
    r"sessions?|workouts?|intervals?|tempo|threshold|rehearsal|tests?|lifts?|lifting|gym|"
    r"train(?:ing)?|trainer)\b",
    re.I,
)
_OBLIGATION_RE = re.compile(
    r"\b(?:exams?|midterms?|finals?|quiz(?:zes)?|class(?:es)?|labs?|assignments?|papers?|"
    r"essays?|due|deadlines?|shifts?|study(?:ing)?|school|meetings?|interview|appointment)\b",
    re.I,
)

RACE_WINDOW_DAYS = 14          # the taper: a flat no
PEAK_WINDOW_DAYS = 28          # the heaviest load of the plan: a yes is a short one
STRICT_PHASES = frozenset({"build", "specific", "peak", "taper"})
_FALLBACK_STRICT_DAYS = 84     # no phase on record: strict inside twelve weeks

VERDICTS = ("hard_no", "not_this_night", "go_and_move", "go", "celebrate")

HOW_TO_ANSWER = {
    "hard_no": (
        "No. He asked for this one rough, in his own words 'FUCK YOU GET TO BED': short, "
        "loud and sworn. Give the days to the race and stop. No lecture, no stats, no "
        "softening. It is a friend shouting, not contempt, and never an insult about him. If "
        "what keeps him up is school he cannot move, the no becomes how the sleep gets "
        "protected around it."
    ),
    "not_this_night": (
        "No for this night as the plan stands, with the reason in a clause. Then the trade "
        "he can make: a night from `clear_nights`, or moving the key session once and what "
        "that costs. If he takes the trade it becomes a yes. Firm, not angry."
    ),
    "go_and_move": (
        "Yes. Then move or soften the next day's key session with an adjustment block so it "
        "is not done hungover or short of sleep, and give the cost in a clause. The key work "
        "stays in the week."
    ),
    "go": (
        "Yes, plainly: no guilt and no lecture. Permission, not a suggestion to drink, and "
        "never a number of drinks. At most one line from `damage_control`. If `keep_it_light` "
        "is set, say so in a clause and why."
    ),
    "celebrate": "The race is done by then. Yes. He earned it.",
}
# Not a verdict: what to say when he named a night the check could not place.
HOW_TO_ANSWER_UNCLEAR = (
    "He named a night this check could not place on the calendar, so there is no verdict "
    "yet. Do not answer for tonight and do not guess the date. Ask which night or date he "
    "means in one short line, and give no yes and no no until he says."
)

DAMAGE_CONTROL_ALCOHOL = (
    "A proper meal with protein first, above all after a training day.",
    "Water alongside, and home early enough for real sleep.",
    "Next morning easy, short or off. Nothing hard or long, and no sweating it out.",
    "Less costs less: the recovery hit grows with the amount.",
)
DAMAGE_CONTROL_LATE = (
    "Protect the sleep on the far side: a later start beats a shorter night.",
    "Next morning easy or flexible. Quality moves; it is not forced.",
)
# A party or a night out where he has not said he will drink.
DAMAGE_CONTROL_IF_DRINKING = "If he drinks: a proper meal first, water alongside, and less costs less."
LIMITS = (
    "Worked out from the race date and the stored plan only. It cannot see illness, injury "
    "or how he has been sleeping: if `todays_readiness` shows he is run down, or he says he "
    "is sick, the answer is bed whatever the verdict. It is present whenever one of his last "
    "few messages mentioned a night out, so use it only if that is what he is asking now."
)

_NEGATED_RE = re.compile(
    r"\b(?:no|not|non|without|never|nothing)\b[\s-]*\w+(?:\s+(?:sets?|work|efforts?|reps?|pace))?",
    re.I)
_QUALITY_RE = re.compile(
    r"threshold|vo2|race[- ]?(?:pace|specific|effort)|70\.3[- ]effort|tempo|intervals?|\bcss\b|"
    r"sharpen|sweet ?spot|\bhard\b",
    re.I,
)
# "Z2-tempo" is the generator's label for the endurance swim: aerobic with a lift at
# the top of the range, not a quality session.
_AEROBIC_RANGE_RE = re.compile(r"\bz(?:one ?)?[12]\s*(?:-|to|/)\s*tempo\b", re.I)
_TEST_RE = re.compile(r"\btest\b|time trial|\btt\b|rehearsal|benchmark", re.I)
_LONG_RE = re.compile(r"\blong\b", re.I)
LONG_RUN_MIN = 90
LONG_RIDE_MIN = 150


# ---------------------------------------------------------------- reference


def _clauses(text: Any) -> list[str]:
    return [part.strip() for part in _CLAUSE_SPLIT_RE.split(str(text or "")) if part.strip()]


def _party_clause(clause: str) -> bool:
    if _PARTY_NOUN_RE.search(clause):
        return True
    return bool(_OUTING_RE.search(clause)) and not _TRAINING_PURPOSE_RE.search(clause)


def _alcohol_clause(clause: str) -> bool:
    clause = _NOT_ALCOHOL_RE.sub(" ", clause)
    if _ALCOHOL_RE.search(clause):
        return True
    if _BAR_RE.search(clause) and not _LIFT_RE.search(clause):
        return True
    if not _DRINK_WORD_RE.search(clause):
        return False
    if _party_clause(clause):
        return True
    if _FUEL_CONTEXT_RE.search(clause):
        return False
    if _SOCIAL_RE.search(clause):
        return True
    return bool(_PERMISSION_RE.search(clause)) and not _DRINK_AMOUNT_RE.search(clause)


def _night_clause(clause: str) -> bool:
    """A clause about a night out that has not happened yet."""
    if _PAST_RE.search(clause) and not _AHEAD_RE.search(clause):
        return False
    if _ABSTAIN_RE.search(clause) and not _ASKING_RE.search(clause):
        return False
    return _alcohol_clause(clause) or _party_clause(clause) or bool(_LATE_RE.search(clause))


def mentions_alcohol(text: Any) -> bool:
    """True when the text is about drinking alcohol, past or planned."""
    return any(_alcohol_clause(clause) for clause in _clauses(text))


def is_night_out_query(text: Any) -> bool:
    """True when the athlete is asking about drinking, a party or a late night ahead."""
    return any(_night_clause(clause) for clause in _clauses(text))


def topics_for(text: Any, *, mode: Any = "TRIATHLON", limit: int = 3) -> list[str]:
    """The topics a message is about, most strongly matched first."""
    value = str(text or "")
    if not value.strip():
        return []
    triathlon = str(mode or "").upper() == "TRIATHLON"
    cue = bool(_CUE_RE.search(value))
    alcohol = mentions_alcohol(value) or bool(_AFTERMATH_RE.search(value))
    scored: list[tuple[int, int, str]] = []
    for order, (key, always, subject) in enumerate(_ROUTES):
        if key in TRI_ONLY and not triathlon:
            continue
        if key == "alcohol":
            score = 2 if alcohol else (
                1 if any(_party_clause(clause) for clause in _clauses(value)) else 0)
        else:
            score = 2 * len(always.findall(value)) if always is not None else 0
            if subject is not None and cue and subject.search(value):
                score += 1
            elif (key == "fuel" and not alcohol and _DRINK_WORD_RE.search(value)
                  and (cue or _FUEL_CONTEXT_RE.search(value))):
                score += 1                # "what should I drink on the bike"
        if score:
            scored.append((-score, order, key))
    return [key for _, _, key in sorted(scored)[:max(0, limit)]]


def context_for(text: Any, *, mode: Any = "TRIATHLON", limit: int = 3) -> dict[str, Any] | None:
    """The reference for what this message is about, or None when it is about none of it."""
    keys = topics_for(text, mode=mode, limit=limit)
    if not keys:
        return None
    return {
        "reviewed": REVIEWED,
        "how_to_use": HOW_TO_USE,
        "topics": {key: TOPICS[key] for key in keys},
    }


# ----------------------------------------------------------- night-out check


def _as_date(value: Any) -> datetime.date | None:
    if isinstance(value, datetime.datetime):
        return value.date()
    if isinstance(value, datetime.date):
        return value
    try:
        return datetime.date.fromisoformat(str(value or "")[:10])
    except ValueError:
        return None


def _next_weekday(today: datetime.date, index: int, *, following_week: bool = False) -> datetime.date:
    """The coming occurrence of a weekday, today included."""
    night = today + datetime.timedelta(days=(index - today.weekday()) % 7)
    week_end = today + datetime.timedelta(days=6 - today.weekday())
    if following_week and night <= week_end:
        night += datetime.timedelta(days=7)
    return night


def _month_day(today: datetime.date, month: int, day: int) -> datetime.date | None:
    for year in (today.year, today.year + 1):
        try:
            night = datetime.date(year, month, day)
        except ValueError:
            return None
        if night >= today:
            return night
    return None


def _is_plain_word(line: str, match: re.Match[str]) -> bool:
    """True when "sat" or "sun" is the ordinary word, not a day."""
    before = line[:match.start()].rstrip().lower()
    after = line[match.end():].lstrip().lower()
    if match.group(2).lower() == "sat":
        return bool(re.search(r"\b(?:i|we|he|she|they|you|just)$", before)
                    or re.match(r"(?:down|on|in|at|around|up|out|there|here|with|for)\b", after))
    return bool(before.endswith("the")
                or re.match(r"(?:is|was|came|comes|goes|sets|rises|burn|screen)", after))


def _count(raw: str) -> int:
    raw = raw.lower()
    if "couple" in raw:
        return 2
    return _WORD_NUMBERS.get(raw) or int(raw)


def _ordinal_day(today: datetime.date, number: int, *, weekday: int | None = None,
                 next_month: bool = False) -> datetime.date | None:
    """The coming date with this day of the month, looking no further than next month."""
    year, month = today.year, today.month
    for attempt in range(2):
        try:
            when = datetime.date(year, month, number)
        except ValueError:
            when = None
        if (when is not None and when >= today and not (next_month and attempt == 0)
                and (weekday is None or when.weekday() == weekday)):
            return when
        year, month = (year + 1, 1) if month == 12 else (year, month + 1)
    return None


def _strongest(cues: Any) -> str:
    return next((kind for kind in ("far", "next_week", "vague") if kind in cues), "")


def _dates_in(line: str, today: datetime.date, race: datetime.date | None, *,
              weekdays: str = "coming",
              ) -> tuple[list[datetime.date], list[datetime.date], str]:
    """(nights named as nights, other dates named, cue) in one clause of text.

    Each phrase is blanked once it is read, so a looser pattern cannot read it a
    second time. `cue` says a night was named that could not be placed: "far",
    "next_week" or "vague". `weekdays` is the week a bare weekday falls in:
    "coming", "following", or "skip" when that is not known.
    """
    explicit: list[datetime.date] = []
    loose: list[datetime.date] = []
    cues: set[str] = set()
    one_day = datetime.timedelta(days=1)
    work = line

    def blank(start: int, end: int) -> None:
        nonlocal work
        work = work[:start] + " " * (end - start) + work[end:]

    def take(pattern: re.Pattern[str]) -> list[re.Match[str]]:
        found = list(pattern.finditer(work))
        for match in found:
            blank(*match.span())
        return found

    def weekend(friday: datetime.date) -> None:
        loose.extend((friday, friday + one_day))

    take(_LAST_RE)
    for match in list(_COUNTDOWN_RE.finditer(work)):
        if (not _RACE_NOUN_RE.match(match.group("noun"))
                and _AFTER_WORD_RE.search(work[:match.start()])):
            continue                      # "after my long run in 3 days": that day is the night
        blank(*match.span("span"))
    take(_COUNTDOWN_FIRST_RE)

    for match in take(_ISO_RE):
        when = _as_date(match.group(0))
        if when is not None:
            loose.append(when)
    for match in take(_WEEKEND_OF_RE):
        month = match.group("month") or match.group("month2")
        number = int(match.group("day") or match.group("day2"))
        when = (_month_day(today, _MONTHS[month[:3].lower()], number) if month
                else _ordinal_day(today, number))
        if when is not None and when.weekday() >= 4:
            weekend(when - datetime.timedelta(days=when.weekday() - 4))
        else:
            cues.add("vague")
    for match in take(_WEEKEND_RACE_RE):
        if race is None:
            cues.add("far")
            continue
        friday = race - datetime.timedelta(days=(race.weekday() - 4) % 7)
        if match.group(1).lower() == "after":
            friday += datetime.timedelta(days=7)
        elif race.weekday() >= 4:
            friday -= datetime.timedelta(days=7)
        weekend(friday)
    for pattern in (_MONTH_DAY_RE, _DAY_MONTH_RE):
        for match in take(pattern):
            when = _month_day(today, _MONTHS[match.group("month")[:3].lower()],
                              int(match.group("day")))
            name = match.group("weekday")
            if when is None or (name and when.weekday() != _DAY_INDEX[name[:3].lower()]):
                cues.add("vague")         # 31 June, or a weekday that is not that date
            else:
                loose.append(when)
    # After the race, a weekday named beside it counts from race day, not from today.
    base = today
    if race is not None:
        if take(_RACE_EVE_RE):
            explicit.append(race - one_day)
        if take(_AFTER_RACE_RE):
            explicit.append(race)
            base = max(today, race)
    for match in take(_EVE_OF_RE):
        name = match.group("day").lower()
        when = (today + one_day if name.startswith("t") and name[:3] not in _DAY_INDEX
                else _next_weekday(today, _DAY_INDEX[name[:3]],
                                   following_week=(match.group("next") or "").lower() == "next"))
        about = f"{match.group('what')} {work[match.end():match.end() + 30]}"
        if race is not None and _RACE_HEAD_RE.search(match.group("what").strip()):
            loose.append(race - one_day)  # "before the race on Sunday": race Sunday
            continue
        if match.group("lead"):
            target = explicit
        elif _PLAN_WORD_RE.search(about):
            target = loose
        else:
            cues.add("vague")             # "before Friday" is not one night
            continue
        night = when - one_day
        target.append(night if night >= today else night + datetime.timedelta(days=7))
    for match in take(_FROM_RE):
        base = match.group(3).lower()
        start = (today if base in {"now", "today", "tonight"}
                 else today + one_day if base == "tomorrow"
                 else _next_weekday(today, _DAY_INDEX[base[:3]]))
        step = 7 if match.group(2).lower() == "week" else 1
        loose.append(start + datetime.timedelta(days=_count(match.group(1)) * step))
    for match in take(_DAY_WEEK_RE):
        loose.append(_next_weekday(today, _DAY_INDEX[match.group(1)[:3].lower()])
                     + datetime.timedelta(days=7))
    if take(_TONIGHT_RE):
        explicit.append(today)
    for match in take(_TOMORROW_RE):
        (explicit if match.group(1) else loose).append(today + one_day)
    for match in take(_DAY_ORDINAL_RE):
        when = _ordinal_day(today, int(match.group(2)),
                            weekday=_DAY_INDEX[match.group(1)[:3].lower()])
        if when is None:
            cues.add("vague")
        else:
            loose.append(when)

    # A week or a month named without a day frames every bare weekday beside it.
    far = bool(_FAR_RE.search(work))
    next_week = bool(_NEXT_WEEK_RE.search(work))
    if far or weekdays == "skip":
        mode = "skip"
    else:
        mode = "following" if next_week or weekdays == "following" else "coming"
    placed = False
    for match in take(_WEEKEND_RE):
        if mode == "skip":
            continue
        placed = True
        if mode == "following" or (match.group(1) or "").lower() == "next":
            weekend(_next_weekday(today, 4, following_week=True))
        elif today.weekday() == 5:
            loose.append(today)           # asked on the Saturday itself
        else:
            weekend(_next_weekday(today, 4))
    snapshot = work
    for match in take(_DAY_RE):
        lead, name, night = match.group(1), match.group(2).lower(), match.group(3)
        if name in {"sat", "sun"} and not (lead or night) and _is_plain_word(snapshot, match):
            continue                      # "I sat down", "the sun came out"
        if mode == "skip":
            continue
        placed = True
        when = _next_weekday(
            base, _DAY_INDEX[name[:3]],
            following_week=mode == "following" or (lead or "").lower() == "next")
        (explicit if night else loose).append(when)
    for match in take(_ORDINAL_RE):
        when = _ordinal_day(today, int(match.group(1)),
                            next_month=bool(_NEXT_MONTH_RE.search(work)))
        if when is None:
            cues.add("vague")
        else:
            loose.append(when)
    for match in take(_IN_RE):
        step = 7 if match.group(2).lower() == "week" else 1
        loose.append(today + datetime.timedelta(days=_count(match.group(1)) * step))
    if take(_FORTNIGHT_RE):
        loose.append(today + datetime.timedelta(days=14))

    if far:
        cues.add("far")
    if next_week and not placed:
        cues.add("next_week")
    if _EVE_LEFT_RE.search(work) or _VAGUE_RE.search(work):
        cues.add("vague")
    return explicit, loose, _strongest(cues)


def _reading(line: str, today: datetime.date, race: datetime.date | None,
             carry: str = "") -> tuple[list[datetime.date], str] | None:
    """(nights, cue) for one message, or None when it is not about a night out.

    No nights and a cue means he named a night that cannot be placed on the
    calendar. `carry` is the cue of the question this message may be answering.
    """
    clauses = _clauses(line)
    hot = [clause for clause in clauses if _night_clause(clause)]
    if not hot:
        return None
    mode = {"next_week": "following", "far": "skip"}.get(carry, "coming")
    explicit: list[datetime.date] = []
    loose: list[datetime.date] = []
    cues: list[str] = []
    for clause in hot:
        named, other, cue = _dates_in(clause, today, race, weekdays=mode)
        explicit.extend(named)
        loose.extend(other)
        cues.append(cue)
    # A night named as a night ("tonight", "Friday night") is the question. Any
    # other date beside it is usually the session he is worried about.
    nights = explicit or loose
    # A day in a clause about a session or a deadline belongs to that, not to a night.
    rest = [clause for clause in clauses if clause not in hot
            and not (_PLAN_WORD_RE.search(clause) or _OBLIGATION_RE.search(clause))]
    for clause in rest:
        if _FOLLOW_RE.search(clause):
            named, other, _ = _dates_in(clause, today, race, weekdays=mode)
            nights = nights + named + other
    if not nights:
        # "The boys are having a thing on Friday. Can I drink?": the night sits in
        # the clause next door.
        cues.extend(_dates_in(clause, today, race, weekdays=mode)[2] for clause in rest)
        if _strongest(cues) in {"far", "next_week"}:
            mode = "skip"                 # which week a bare weekday belongs to is not known
        named_all: list[datetime.date] = []
        other_all: list[datetime.date] = []
        for clause in rest:
            named, other, _ = _dates_in(clause, today, race, weekdays=mode)
            named_all.extend(named)
            other_all.extend(other)
        nights = named_all or other_all
    if nights:
        return nights, ""
    cue = _strongest(cues) or carry
    # No date cue at all is tonight. A cue that could not be placed is not.
    return ([], cue) if cue else ([today], "")


def _offered(line: str, today: datetime.date, race: datetime.date | None,
             carry: str) -> tuple[list[datetime.date], str] | None:
    """Another night offered for the question already asked, or None when the
    follow-up is about something else ("what if I move the long ride to Sunday")."""
    mode = {"next_week": "following", "far": "skip"}.get(carry, "coming")
    nights: list[datetime.date] = []
    cues: list[str] = []
    for clause in _clauses(line):
        if _PLAN_WORD_RE.search(clause) or _OBLIGATION_RE.search(clause):
            continue
        named, other, cue = _dates_in(clause, today, race, weekdays=mode)
        nights = nights + named + other
        cues.append(cue)
    if nights:
        return nights, ""
    cue = _strongest(cues)
    return ([], cue) if cue else None


def _asked(text: Any, day: datetime.date, race: datetime.date | None,
           limit: int = 3) -> tuple[list[datetime.date], bool]:
    """(nights asked about, True when a night was named that cannot be placed)."""
    lines = [line for line in str(text or "").splitlines() if line.strip()]
    if not lines:
        return [], False
    earlier = None
    for line in reversed(lines[:-1]):
        earlier = _reading(line, day, race)
        if earlier is not None:
            break
    carry = earlier[1] if earlier is not None else ""
    reading = _reading(lines[-1], day, race, carry)
    if reading is None:
        if earlier is None:
            return [], False
        last = lines[-1]
        reading = earlier
        if carry or _FOLLOW_RE.search(last) or len(last.split()) <= 3:
            reading = _offered(last, day, race, carry) or earlier
    nights, cue = reading
    if cue and not nights:
        return [], True
    return sorted({night for night in nights if night >= day})[:max(1, limit)], False


def night_dates(text: Any, *, today: Any, race_date: Any = None, limit: int = 3) -> list[datetime.date]:
    """The nights the athlete is asking about, or [] when he is not asking.

    The coach routes on the last few messages joined by newlines, newest last.
    The newest message decides. When it is not about a night out but an earlier
    one was, that earlier night still stands (he may be arguing the answer), and
    a short follow-up such as "what about Saturday instead" replaces it. A
    follow-up about a session ("what if I move the long ride to Sunday") does not.

    Also [] when he named a night that cannot be placed on the calendar ("next
    week", "on my birthday"): see `night_is_unclear`. It is never read as tonight.
    """
    day = _as_date(today)
    if day is None:
        return []
    return _asked(text, day, _as_date(race_date), limit)[0]


def night_is_unclear(text: Any, *, today: Any, race_date: Any = None) -> bool:
    """True when he asked about a night out but the night cannot be placed on the calendar."""
    day = _as_date(today)
    return day is not None and _asked(text, day, _as_date(race_date))[1]


def key_kind(row: Any) -> str | None:
    """Why a planned day is a key session, or None when it is not one."""
    if not isinstance(row, dict) or row.get("is_rest"):
        return None
    discipline = str(row.get("discipline") or "").lower()
    if discipline in {"", "rest", "recovery", "strength"}:
        return None
    if discipline == "race":
        return "race"
    label = _NEGATED_RE.sub(" ", f"{row.get('intensity') or ''} {row.get('title') or ''}")
    label = _AEROBIC_RANGE_RE.sub(" ", label)
    if _TEST_RE.search(label):
        return "test"
    if discipline == "brick":
        return "brick"
    if _QUALITY_RE.search(label):
        return "quality"
    duration = row.get("duration_min")
    minutes = float(duration) if isinstance(duration, (int, float)) and not isinstance(duration, bool) else 0.0
    if discipline in {"run", "bike"}:
        floor = LONG_RUN_MIN if discipline == "run" else LONG_RIDE_MIN
        if _LONG_RE.search(label) or minutes >= floor:
            return "long"
    return None


def _session_name(row: dict[str, Any], kind: str) -> str:
    discipline = str(row.get("discipline") or "").lower()
    if kind == "race":
        return "a race"
    if kind == "test":
        return "a test or rehearsal"
    if kind == "brick":
        return "the brick"
    if kind == "long":
        return "the long ride" if discipline == "bike" else "the long run"
    return f"{discipline} quality"


def _summary(row: Any, date: datetime.date) -> dict[str, Any] | None:
    if not isinstance(row, dict):
        return None
    return {
        "date": date.isoformat(),
        "weekday": _WEEKDAYS[date.weekday()],
        "title": str(row.get("title") or "").replace(" — ", ": ").replace("—", "-"),
        "discipline": row.get("discipline"),
        "duration_min": row.get("duration_min"),
        "intensity": row.get("intensity"),
        "key": key_kind(row),
    }


def _judge(night: datetime.date, *, race: datetime.date | None, by_date: dict[str, Any],
           block_phase: Any) -> dict[str, Any]:
    one_day = datetime.timedelta(days=1)
    tomorrow, after = night + one_day, night + 2 * one_day
    next_row = by_date.get(tomorrow.isoformat())
    days = (race - night).days if race is not None else None
    kind = key_kind(next_row)
    next_name = _WEEKDAYS[tomorrow.weekday()]
    phase = str((next_row or {}).get("phase") or block_phase or "").lower()
    strict = (phase in STRICT_PHASES if phase
              else days is not None and 0 <= days <= _FALLBACK_STRICT_DAYS)

    if days == 0:
        verdict, reason = "celebrate", "The race is finished by then."
    elif days is not None and 1 <= days <= RACE_WINDOW_DAYS:
        verdict = "hard_no"
        reason = ("The race is tomorrow." if days == 1 else
                  f"{days} days to the race. Inside two weeks every night is part of the taper.")
    elif kind == "race":
        verdict, reason = "not_this_night", f"{next_name} is a race."
    elif kind and strict:
        verdict = "not_this_night"
        reason = (f"{next_name} is {_session_name(next_row, kind)}, and this far into the "
                  "block the key sessions hold.")
    elif kind:
        verdict = "go_and_move"
        reason = (f"{next_name} has {_session_name(next_row, kind)}, but this early in the "
                  "block it can move.")
    elif next_row is None:
        verdict, reason = "go", f"No session on record for {next_name}."
    else:
        verdict, reason = "go", f"Nothing important sits behind it on {next_name}."

    out: dict[str, Any] = {
        "night": night.isoformat(),
        "weekday": _WEEKDAYS[night.weekday()],
        "days_to_race": days if days is not None and days >= 0 else None,
        "verdict": verdict,
        "reason": reason,
        "next_day": _summary(next_row, tomorrow),
    }
    if verdict in {"go", "go_and_move"}:
        if days is not None and RACE_WINDOW_DAYS < days <= PEAK_WINDOW_DAYS:
            out["keep_it_light"] = True
        same_day = by_date.get(night.isoformat())
        if key_kind(same_day):
            out["trained_that_day"] = _summary(same_day, night)
        after_row = by_date.get(after.isoformat())
        if key_kind(after_row):
            out["day_after"] = _summary(after_row, after)
    return out


def night_out_check(text: Any, *, today: Any, race_date: Any = None,
                    plan_days: Any = (), block_phase: Any = None) -> dict[str, Any] | None:
    """A verdict for each night the athlete asked about, or None if he did not ask.

    `plan_days` are stored plan rows covering the nights in question and the two
    days after each; a night with no row behind it is judged on the race date alone.
    """
    day = _as_date(today)
    if day is None:
        return None
    race = _as_date(race_date)
    nights, unclear = _asked(text, day, race)
    alcohol = mentions_alcohol(text)
    party = not alcohol and any(_party_clause(clause) for clause in _clauses(text))
    asked_about = "alcohol" if alcohol else "night_out" if party else "late_night"
    if unclear:
        # No verdict is better than a confident one for the wrong night.
        return {
            "asked_about": asked_about,
            "nights": [],
            "night_unclear": True,
            "how_to_answer": {"unclear": HOW_TO_ANSWER_UNCLEAR},
            "limits": LIMITS,
        }
    if not nights:
        return None
    by_date: dict[str, Any] = {}
    for row in plan_days or ():
        if isinstance(row, dict) and row.get("date"):
            by_date.setdefault(str(row["date"])[:10], row)
    judged = [_judge(night, race=race, by_date=by_date, block_phase=block_phase)
              for night in nights]
    verdicts = {item["verdict"] for item in judged}
    out: dict[str, Any] = {
        "asked_about": asked_about,
        "nights": judged,
        "how_to_answer": {name: HOW_TO_ANSWER[name] for name in VERDICTS if name in verdicts},
    }
    if "not_this_night" in verdicts:
        clear = []
        for offset in range(8):
            night = day + datetime.timedelta(days=offset)
            if night in nights or (night + datetime.timedelta(days=1)).isoformat() not in by_date:
                continue
            if _judge(night, race=race, by_date=by_date,
                      block_phase=block_phase)["verdict"] == "go":
                clear.append({"night": night.isoformat(), "weekday": _WEEKDAYS[night.weekday()]})
        out["clear_nights"] = clear[:3]
    if verdicts & {"go", "go_and_move", "celebrate"}:
        out["damage_control"] = (
            list(DAMAGE_CONTROL_ALCOHOL) if alcohol
            else [*DAMAGE_CONTROL_LATE, DAMAGE_CONTROL_IF_DRINKING] if party
            else list(DAMAGE_CONTROL_LATE))
    out["limits"] = LIMITS
    return out
