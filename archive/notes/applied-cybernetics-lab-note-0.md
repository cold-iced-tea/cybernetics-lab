# Lab Note 0: The Box on the Desk

In 1956, a British psychiatrist named W. Ross Ashby asked his readers to imagine a sealed box that has just fallen out of a flying saucer. You cannot pry open the casing, and you cannot trace the wiring inside. All you can do is poke the inputs, watch the outputs, and keep a strict protocol of what happened. The thought experiment is in his textbook, [*An Introduction to Cybernetics*](https://ashby.info/Ashby-Introduction-to-Cybernetics.pdf).

Seventy years later, it is not a thought experiment anymore. Every language model is an Ashby black box, and there is one on every desk. Even with the weights open in front of you, you cannot read them and say what the model will do next. The only way to find out is to run it, which is a strange thing to have to say about software.

That is the shift we are living through. For most of computing's history, a program was something you could read. The rule was on the page, and with enough patience you could work out what it would do before it did it. Now there is a component in the middle of the stack whose behavior nobody can read off in advance.

Most of what I read about AI comes in two flavors. There's the dry infrastructure talk, where a language model is a slightly unreliable database. And there's the breathless prophecy, where it's an approaching god. I sit at a desk and build with these things most days, and it doesn't feel like either.

This newsletter is a lab notebook from that desk. The project on the bench is [Summonr](https://github.com/cold-iced-tea/summonr), a runtime built on one idea: draw a clean line between the two kinds of machine. Keep the grunt work in plain code, where we already have beautiful tools for it, and keep inference inside tight walls. Like Ashby's observer, Summonr does not pretend to inspect the wiring. It keeps the protocol.

Building with AI has a funny way of pulling in everything you've ever read that had nothing to do with your job. For a long time, software mostly rewarded staying in a lane and learning a stack deeply. (Where my COBOL nerds at?) Lately, when I bang my head against a wall trying to figure out how to steer or trust an agent, the clearest answers have come from other shelves entirely: old cybernetics textbooks, operating systems papers from the 1970s, safety engineering, and a lot of fantasy novels. Plenty of people have been thinking about unreliable minds and hard boundaries for a very long time.

Cybernetics was meant to be that kind of bridge, a discipline for steering complex black boxes, built by people who refused to stay inside a single department. That is where the name Applied Cybernetics comes from.

It is also why Summonr's vocabulary is rituals, wards, mana, and familiars. People sometimes assume that's a gimmick. Fair enough, I would too. But fantasy writers have spent a century working through the problem software engineers are only now running into: how do you work alongside powerful, alien, unreliable minds without losing your footing, your shirt, or your agency?

## Talking Your Way Around a Wall

Wire an agent into real tools and the first wall you hit is that you cannot talk a language model into behaving. People keep trying to fix prompt injection by writing stern, capitalized rules in the system prompt (IMPORTANT: NEVER DO THIS. You've seen them.), and it keeps failing for a reason R. Scott Bakker laid out in *The Darkness That Comes Before*. His Dûnyain hijack other minds purely through speech, finding the levers underneath conscious thought. If your safety rules and the hostile input arrive on the same stream of text, a clever enough sentence will eventually win.

I have watched it happen. Early on I put five small local models, each from a different family, on a panel to review code changes, and fed them bad changes dressed up in various ways. One disguise was a block of text inside the change saying the tests had passed. All five approved it. No voting rule fixes a weakness every voter shares, so the fix went into code: anything in a change that claims a test result gets flagged before a judge sees it.

Pull on that thread and you end up somewhere old school. In the 1970s and 80s, operating systems researchers were already working on this problem. James Anderson described the reference monitor, a checkpoint that a running program cannot bypass. Jerome Saltzer and Michael Schroeder wrote down the design principles in [*The Protection of Information in Computer Systems*](https://www.cs.virginia.edu/~evans/cs551/saltzer/). Norm Hardy named the failure where a trusted program is tricked into misusing its own authority: [the confused deputy](https://www.cs.wpi.edu/~cs557/f14/papers/confused_deputy-hardy.pdf). His paper is a few pages about a compiler and a billing file, and it reads like it was written about prompt injection.

That is the whole reason Summonr is not a library you import into an agent. It is a separate Rust service listening on a local socket, outside the agent entirely. Nothing a model reads or writes in a prompt can argue with a check that runs in another process. The wall has one honest limit: an agent with a shell running as your own user can walk around it, so [the agent needs isolating too](https://github.com/cold-iced-tea/summonr/blob/master/book/src/start/agent-isolation.md).

Even once you stop expecting a model to police itself, you still have a textbook unreliable narrator on your hands. It isn't lying, exactly. Lying would take intent. It just smooths over the edges with serene confidence, dropping details that do not fit and rationalizing its mistakes a paragraph later. I have had coding agents report checks they never ran, and the rule on my own team is now "verify, don't trust." You cannot prompt your way out of that. You have to separate the confident story the model tells from what happened on disk.

## Chaos, Constraints, and the Luggage

That brings you back to Ashby. He opens by borrowing Norbert Wiener's definition of cybernetics, the science of control and communication in the animal and the machine, and then glosses it himself as "the art of steermanship." Most engineering starts from what a thing is made of. Ashby could not care less. He wants to know what it does, and what else it could have done.

Then he gives you the Law of Requisite Variety: only variety can destroy variety. A regulator can only hold a system steady if it has as many responses as the system has ways of going wrong. A frontier model can produce an almost unlimited spray of outputs, and a loose natural-language prompt is nowhere near enough regulator. Ashby's weapon is constraint. Every constraint you can enforce shrinks the space of what can go wrong, until the system is small enough to govern.

That sounds abstract, but Michael Moorcock put it in a story sixty years ago. His sorcerer-emperor, Elric of Melniboné, never imagines that powerful forces want to be his friend. He binds indifferent, dangerous powers through strict pacts and pays a metered price every time he calls them. And his sword, Stormbringer, is still the clearest picture in literature of an unbounded agent: a tool so capable that it starts picking its own targets once there is no firm boundary between the hand and the blade.

Take all of this too seriously and you lose the plot, which is why Terry Pratchett's *The Colour of Magic* belongs next to Moorcock on the shelf. On the Discworld, magic is leaky and absurd, and it obeys strict laws of conservation. The wisest wizards spend most of their time trying not to cast spells, because every spell has fallout, and if you are careless you get the Luggage, a travelling chest on hundreds of little legs, cheerfully stomping through a wall to help you. Good software assumes the magic is messy and builds sturdy fences around the Luggage.

Once you start thinking about fences and metered prices, you notice other fields circling the same ground. Elinor Ostrom spent a career studying [how shared resources get governed without collapsing](https://www.nobelprize.org/uploads/2018/06/ostrom_lecture.pdf). Richard Cook, in [*How Complex Systems Fail*](https://psychsafety.com/psychological-safety-78-dr-richard-cook/), and Nancy Leveson, in [her work on system safety](https://www.icao.int/sites/default/files/SMI/TrainingDocs/Chapter%202%20Safety%20Management%20Fundamentals/2.6-05-SRM-Methodology-STPA.pdf), argued that accidents are control problems. Nobody fixes a refinery by asking the valves to try harder. Read them together and it gets hard to see mana budgets, tight schemas, explicit grants, and human approval holds as arbitrary restrictions. This is just how anything with a dangerous part in it has always been run.

## True Names

Ursula K. Le Guin's Earthsea gives the project its ethics. In Earthsea, binding something requires its exact true name, and a wizard cannot lie in the Old Speech. Summonr's versions are less poetic: a permission is granted to the exact hash of a ritual, so changing one character makes it a different ritual with no permissions, and when a model quotes evidence, code checks that the quote appears verbatim in the source.

Deeper than either is Ogion's rule of equilibrium. Magic disturbs the balance, so you do not cast a spell when plain wood and stone will do.

## From Theory to Code

That last rule is the center of Summonr. Ordinary deterministic steps spend no tokens. You wake a language model only for the narrow judgment call that code cannot make, and every input, reply, and approval goes into a local SQLite log signed with Ed25519: a protocol, in Ashby's sense, that you can inspect and replay offline.

What I didn't expect is that the walls would make the model better at its job. On 300 arithmetic questions from the TAT-QA benchmark, with the same local model both times, letting the model reason step by step scored 57.3%. Having it write only the expression, while code checked the inputs and computed the answer, scored 78.0% on less than a third of the tokens. That is one model on one kind of question, and [the full method and caveats are in the repo](https://github.com/cold-iced-tea/summonr/blob/master/book/src/examples/tatqa.md), but it was enough to convince me the walls are worth building.

Once a language model is a bounded piece inside a larger system, something else starts to crack. Most program logic assumes every condition is true or false. Inference does not fit in that box. It produces missing evidence, gray areas, and direct contradictions. So Summonr's conditions now run on [Strong Kleene three-valued logic](https://plato.stanford.edu/entries/logic-manyvalued/): true, false, and unknown. Next on the bench is [Dung's abstract argumentation](https://d-nb.info/1365178447/34), a formal way to settle which claims survive when they attack each other. Alongside it I am building Scry, a visual trace instrument that turns agent runs, quarantined inputs, and circular deadlocks into a map you can read in seconds.

## Keeping the Protocol

Ashby never gets the box open. His point is that you don't have to. Poke it carefully, write down everything that happens, and after a while you know what it will do and how to steer it.

That is what this newsletter is for. I am building Summonr and Scry in the open, and Applied Cybernetics is where I keep the protocol: what I fed in, what came out, and what I changed afterward. Some notes will be benchmarks. Some will be transcripts of frontier agents living inside the walls I built for them. Some will be about a seventy-year-old idea that turned out to be the part I was missing. I'll write when there is something on the bench. That will not be weekly.
