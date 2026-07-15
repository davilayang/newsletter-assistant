Title: Md Ismail Sojal

URL Source: https://www.facebook.com/100049332366091/posts/pfbid02xxBRLhGThCNxRkTe6DLz8c5F4DntJreE7Ggy87JczfzPRtAyXNdmQDUE811333H4l

Markdown Content:
# Md Ismail Sojal - RIP be specific in your prompts.... | Facebook

[Log In](https://www.facebook.com/login/device-based/regular/login/?login_attempt=1&next=https%3A%2F%2Fwww.facebook.com%2F100049332366091%2Fposts%2Fpfbid02xxBRLhGThCNxRkTe6DLz8c5F4DntJreE7Ggy87JczfzPRtAyXNdmQDUE811333H4l)

Log In

[Forgot Account?](https://www.facebook.com/recover/initiate?ars=royal_blue_bar)

## Md Ismail Sojal's Post

* * *

[](https://www.facebook.com/0xSojalSec?__cft__[0]=AZa_yXFNZWe9CSmJvs8FxZ1a5FDgoOd9uihtmtOYccEw8vQAGCuJ4xIRnS-IySNr5Ut2ogofrZmv10jo7L5tk-G6U8yQLehun6wZKmigj50K5TLwdfUQx-vwoKhGENe5Oam8JAH0pK17YRxoHDP0MGtnAQGDTjLsqAjS8VJrEhA2CQ&__tn__=%3C%3C%2CP-R)

### [**Md Ismail Sojal**](https://www.facebook.com/0xSojalSec?__cft__[0]=AZa_yXFNZWe9CSmJvs8FxZ1a5FDgoOd9uihtmtOYccEw8vQAGCuJ4xIRnS-IySNr5Ut2ogofrZmv10jo7L5tk-G6U8yQLehun6wZKmigj50K5TLwdfUQx-vwoKhGENe5Oam8JAH0pK17YRxoHDP0MGtnAQGDTjLsqAjS8VJrEhA2CQ&__tn__=-UC%2CP-R)

[1d](https://www.facebook.com/0xSojalSec/posts/pfbid02xxBRLhGThCNxRkTe6DLz8c5F4DntJreE7Ggy87JczfzPRtAyXNdmQDUE811333H4l?__cft__[0]=AZa_yXFNZWe9CSmJvs8FxZ1a5FDgoOd9uihtmtOYccEw8vQAGCuJ4xIRnS-IySNr5Ut2ogofrZmv10jo7L5tk-G6U8yQLehun6wZKmigj50K5TLwdfUQx-vwoKhGENe5Oam8JAH0pK17YRxoHDP0MGtnAQGDTjLsqAjS8VJrEhA2CQ&__tn__=%2CO%2CP-R) · 

RIP be specific in your prompts.

Everyone taught you the same thing, Add detail. Spell it out,Give the model every constraint it needs. 

The more specific, the better.

The research says otherwise.

A study titled Same Task, More Tokens found that LLM reasoning performance degrades significantly as prompt length increases and it kicks in well before you even get close to the model's context limit. We're talking degradation at around 3,000 tokens. Prompts most advanced users are already writing.

Here's what's actually happening under the hood.

When you stuff a prompt with constraints, formatting rules, edge cases, and redundant context, you're not giving the model more signal. You're giving it more noise. The attention mechanism has to spread across every token you added. The relevant parts get diluted. Reasoning collapses.

Researchers call it Lost in the Middle a documented phenomenon where models systematically fail to use information buried in long contexts, even when it's directly relevant. The model finds the beginning. The model finds the end. Everything in the middle becomes fog.

And the irony? The two prompting techniques everyone uses to handle complex tasks Chain-of-Thought and detailed instructions are the most vulnerable to this degradation when inputs get bloated.

So what actually works?

The shift the top AI engineers are making is from specification to direction.

Instead of listing 12 constraints, you define the outcome and give the model space to reason. Instead of write a 300-word formal summary structured around three themes with a conclusion that references the intro, you write synthesize this into a tight executive summary.

The model with room to think beats the model in a cage every time.

This is exactly why Anthropic moved its own internal guidance away from prompt engineering toward context engineering. The game isn't cramming instructions. It's delivering the minimum high-signal context that unlocks the reasoning you want then getting out of the way.

Shorter prompts aren't lazy.

They're the sign you actually understand how the model thinks.

Paper link -/arxiv.org/pdf/2402.14848

[![Image 1](https://scontent-sof1-1.xx.fbcdn.net/v/t39.30808-6/696723881_1516029233384808_1737161626232538083_n.jpg?stp=dst-jpg_p843x403_tt6&_nc_cat=106&ccb=1-7&_nc_sid=833d8c&_nc_ohc=4tIDT1V4E_4Q7kNvwFDFQoS&_nc_oc=AdoeUAGNGYv_PC1k1yg-wQICGUCpNr3HqgP8QJjPPcszGJFtjYRhP2-YKZaT0WjzicnM3ewJ4ktX5jkA4qnd0-Vg&_nc_zt=23&_nc_ht=scontent-sof1-1.xx&_nc_gid=3eY2yCDDBim0Nvv71aU6bw&_nc_ss=7b289&oh=00_Af6y3Fw4diuAVAHdCw-B5YaGFKgHJmqKBk3HPVHialnk3A&oe=6A0B8FF6)](https://www.facebook.com/photo/?fbid=1516029230051475&set=pcb.1516029586718106&__cft__[0]=AZa_yXFNZWe9CSmJvs8FxZ1a5FDgoOd9uihtmtOYccEw8vQAGCuJ4xIRnS-IySNr5Ut2ogofrZmv10jo7L5tk-G6U8yQLehun6wZKmigj50K5TLwdfUQx-vwoKhGENe5Oam8JAH0pK17YRxoHDP0MGtnAQGDTjLsqAjS8VJrEhA2CQ&__tn__=*b0H-R)

[![Image 2](https://scontent-sof1-2.xx.fbcdn.net/v/t39.30808-6/697129584_1516029526718112_258025329339042021_n.jpg?_nc_cat=108&ccb=1-7&_nc_sid=833d8c&_nc_ohc=24Fl8cajiqwQ7kNvwHshCSK&_nc_oc=AdoDn8I1xabYHwts2tgYnBQcmc5A8ixSwf0sZ3A9zcPo6o4VGdjPztUZHj4Skwdm5sxIfCFUGlVzExd6avenuiQU&_nc_zt=23&_nc_ht=scontent-sof1-2.xx&_nc_gid=3eY2yCDDBim0Nvv71aU6bw&_nc_ss=7b289&oh=00_Af6g0JqRpHQcGd30TmV7GOm4gWxgaz62Z9IwXOUwZYzW2Q&oe=6A0BBDD4)](https://www.facebook.com/photo/?fbid=1516029523384779&set=pcb.1516029586718106&__cft__[0]=AZa_yXFNZWe9CSmJvs8FxZ1a5FDgoOd9uihtmtOYccEw8vQAGCuJ4xIRnS-IySNr5Ut2ogofrZmv10jo7L5tk-G6U8yQLehun6wZKmigj50K5TLwdfUQx-vwoKhGENe5Oam8JAH0pK17YRxoHDP0MGtnAQGDTjLsqAjS8VJrEhA2CQ&__tn__=*b1H-R)

![Image 3](blob:http://localhost/85d8b181a20aeb64a3afc2f1c39d2480)

All reactions:

50

6 comments

19 shares

Like

Comment

Man Nick

This is also why people shouldn’t ask chatbots to generate “10 ideas” or “10 examples,” given that you can get better performance from generating, say, 3 items at a time etc

*   [20h](https://www.facebook.com/0xSojalSec/posts/pfbid02xxBRLhGThCNxRkTe6DLz8c5F4DntJreE7Ggy87JczfzPRtAyXNdmQDUE811333H4l?comment_id=2176689433155350&__cft__[0]=AZa_yXFNZWe9CSmJvs8FxZ1a5FDgoOd9uihtmtOYccEw8vQAGCuJ4xIRnS-IySNr5Ut2ogofrZmv10jo7L5tk-G6U8yQLehun6wZKmigj50K5TLwdfUQx-vwoKhGENe5Oam8JAH0pK17YRxoHDP0MGtnAQGDTjLsqAjS8VJrEhA2CQ&__tn__=R]-R) 

[](https://www.facebook.com/brandon.painter.573?comment_id=Y29tbWVudDoxNTE2MDI5NTg2NzE4MTA2Xzk3MjkwNzE0MjAwMzA5MQ%3D%3D&__cft__[0]=AZa_yXFNZWe9CSmJvs8FxZ1a5FDgoOd9uihtmtOYccEw8vQAGCuJ4xIRnS-IySNr5Ut2ogofrZmv10jo7L5tk-G6U8yQLehun6wZKmigj50K5TLwdfUQx-vwoKhGENe5Oam8JAH0pK17YRxoHDP0MGtnAQGDTjLsqAjS8VJrEhA2CQ&__tn__=R]-R)

[Brandon Painter](https://www.facebook.com/brandon.painter.573?comment_id=Y29tbWVudDoxNTE2MDI5NTg2NzE4MTA2Xzk3MjkwNzE0MjAwMzA5MQ%3D%3D&__cft__[0]=AZa_yXFNZWe9CSmJvs8FxZ1a5FDgoOd9uihtmtOYccEw8vQAGCuJ4xIRnS-IySNr5Ut2ogofrZmv10jo7L5tk-G6U8yQLehun6wZKmigj50K5TLwdfUQx-vwoKhGENe5Oam8JAH0pK17YRxoHDP0MGtnAQGDTjLsqAjS8VJrEhA2CQ&__tn__=R]-R)

This research is old (2024) and it is extremely incorrect.

Opus 4.7 and ChatGPT 5.5 guidelines say the exact opposite of what this paper is sharing.

They call it “literal-following” so your prompts need to be as precise as possible with no ambiguity.

Do you notice a difference of ChatGPT 3.5 and 4 on the research graph; not ChatGPT 5.5 or Opus 4.7?

*   [15h](https://www.facebook.com/0xSojalSec/posts/pfbid02xxBRLhGThCNxRkTe6DLz8c5F4DntJreE7Ggy87JczfzPRtAyXNdmQDUE811333H4l?comment_id=972907142003091&__cft__[0]=AZa_yXFNZWe9CSmJvs8FxZ1a5FDgoOd9uihtmtOYccEw8vQAGCuJ4xIRnS-IySNr5Ut2ogofrZmv10jo7L5tk-G6U8yQLehun6wZKmigj50K5TLwdfUQx-vwoKhGENe5Oam8JAH0pK17YRxoHDP0MGtnAQGDTjLsqAjS8VJrEhA2CQ&__tn__=R]-R) 

1

![Image 4](blob:http://localhost/85d8b181a20aeb64a3afc2f1c39d2480)

Patrick Hampton

This is why a concentrated prompt is better than a long winded one. Context. We found while build on top on context the LLM preferred simplicity to steer it.

*   [21h](https://www.facebook.com/0xSojalSec/posts/pfbid02xxBRLhGThCNxRkTe6DLz8c5F4DntJreE7Ggy87JczfzPRtAyXNdmQDUE811333H4l?comment_id=2118898505619573&__cft__[0]=AZa_yXFNZWe9CSmJvs8FxZ1a5FDgoOd9uihtmtOYccEw8vQAGCuJ4xIRnS-IySNr5Ut2ogofrZmv10jo7L5tk-G6U8yQLehun6wZKmigj50K5TLwdfUQx-vwoKhGENe5Oam8JAH0pK17YRxoHDP0MGtnAQGDTjLsqAjS8VJrEhA2CQ&__tn__=R]-R) 

[](https://www.facebook.com/KhaoticGamingllc.tech?comment_id=Y29tbWVudDoxNTE2MDI5NTg2NzE4MTA2XzEzNjA2MzM3MTI1NTYwMjY%3D&__cft__[0]=AZa_yXFNZWe9CSmJvs8FxZ1a5FDgoOd9uihtmtOYccEw8vQAGCuJ4xIRnS-IySNr5Ut2ogofrZmv10jo7L5tk-G6U8yQLehun6wZKmigj50K5TLwdfUQx-vwoKhGENe5Oam8JAH0pK17YRxoHDP0MGtnAQGDTjLsqAjS8VJrEhA2CQ&__tn__=R]-R)

[Khaotic Gaming Steven Britt](https://www.facebook.com/KhaoticGamingllc.tech?comment_id=Y29tbWVudDoxNTE2MDI5NTg2NzE4MTA2XzEzNjA2MzM3MTI1NTYwMjY%3D&__cft__[0]=AZa_yXFNZWe9CSmJvs8FxZ1a5FDgoOd9uihtmtOYccEw8vQAGCuJ4xIRnS-IySNr5Ut2ogofrZmv10jo7L5tk-G6U8yQLehun6wZKmigj50K5TLwdfUQx-vwoKhGENe5Oam8JAH0pK17YRxoHDP0MGtnAQGDTjLsqAjS8VJrEhA2CQ&__tn__=R]-R)

yeah they made the shift some time back and proceeding prompts compression context tokens its a whole arse thing why i abandoned neural networks lol or one of the reasons

*   [1d](https://www.facebook.com/0xSojalSec/posts/pfbid02xxBRLhGThCNxRkTe6DLz8c5F4DntJreE7Ggy87JczfzPRtAyXNdmQDUE811333H4l?comment_id=1360633712556026&__cft__[0]=AZa_yXFNZWe9CSmJvs8FxZ1a5FDgoOd9uihtmtOYccEw8vQAGCuJ4xIRnS-IySNr5Ut2ogofrZmv10jo7L5tk-G6U8yQLehun6wZKmigj50K5TLwdfUQx-vwoKhGENe5Oam8JAH0pK17YRxoHDP0MGtnAQGDTjLsqAjS8VJrEhA2CQ&__tn__=R]-R) 

[](https://www.facebook.com/people/Grunt-Worker/pfbid02dYDxdBx4Cgt181G32cUVhkEx69QQLmUStSwUjiHVfc7No33hcVrHZThL8N6cHPSol/?comment_id=Y29tbWVudDoxNTE2MDI5NTg2NzE4MTA2XzMyMTA5NDg0NTkxMDc0ODc%3D&__cft__[0]=AZa_yXFNZWe9CSmJvs8FxZ1a5FDgoOd9uihtmtOYccEw8vQAGCuJ4xIRnS-IySNr5Ut2ogofrZmv10jo7L5tk-G6U8yQLehun6wZKmigj50K5TLwdfUQx-vwoKhGENe5Oam8JAH0pK17YRxoHDP0MGtnAQGDTjLsqAjS8VJrEhA2CQ&__tn__=R]-R)

[Grunt Worker](https://www.facebook.com/people/Grunt-Worker/pfbid02dYDxdBx4Cgt181G32cUVhkEx69QQLmUStSwUjiHVfc7No33hcVrHZThL8N6cHPSol/?comment_id=Y29tbWVudDoxNTE2MDI5NTg2NzE4MTA2XzMyMTA5NDg0NTkxMDc0ODc%3D&__cft__[0]=AZa_yXFNZWe9CSmJvs8FxZ1a5FDgoOd9uihtmtOYccEw8vQAGCuJ4xIRnS-IySNr5Ut2ogofrZmv10jo7L5tk-G6U8yQLehun6wZKmigj50K5TLwdfUQx-vwoKhGENe5Oam8JAH0pK17YRxoHDP0MGtnAQGDTjLsqAjS8VJrEhA2CQ&__tn__=R]-R)

[![Image 5: May be an image of text that says 'If you can't explain it simply, you don't understand it well enough. -Albert Einstein'](https://scontent-sof1-2.xx.fbcdn.net/v/t39.30808-6/699397782_969775182129373_8552420239728899492_n.jpg?_nc_cat=109&ccb=1-7&_nc_sid=bd9a62&_nc_ohc=zW3YahFzLzwQ7kNvwGt4-yA&_nc_oc=AdqyCV1eN7Sx4To8vM7YpSjjwqncSVXpEVOccnYVuQaa_hGSYUBu_5nacNx7-SroffNBn1-qPevSp19jIZ50HIZq&_nc_zt=23&_nc_ht=scontent-sof1-2.xx&_nc_gid=3eY2yCDDBim0Nvv71aU6bw&_nc_ss=7b289&oh=00_Af6mM4X_IrwSedP5JzYh3JxCk-Ns3D7XvijnVdp82k0-UQ&oe=6A0B940F)](https://www.facebook.com/photo.php?fbid=969775178796040&set=p.969775178796040&type=3&__cft__[0]=AZa_yXFNZWe9CSmJvs8FxZ1a5FDgoOd9uihtmtOYccEw8vQAGCuJ4xIRnS-IySNr5Ut2ogofrZmv10jo7L5tk-G6U8yQLehun6wZKmigj50K5TLwdfUQx-vwoKhGENe5Oam8JAH0pK17YRxoHDP0MGtnAQGDTjLsqAjS8VJrEhA2CQ&__tn__=R]-R)

*   [17h](https://www.facebook.com/0xSojalSec/posts/pfbid02xxBRLhGThCNxRkTe6DLz8c5F4DntJreE7Ggy87JczfzPRtAyXNdmQDUE811333H4l?comment_id=3210948459107487&__cft__[0]=AZa_yXFNZWe9CSmJvs8FxZ1a5FDgoOd9uihtmtOYccEw8vQAGCuJ4xIRnS-IySNr5Ut2ogofrZmv10jo7L5tk-G6U8yQLehun6wZKmigj50K5TLwdfUQx-vwoKhGENe5Oam8JAH0pK17YRxoHDP0MGtnAQGDTjLsqAjS8VJrEhA2CQ&__tn__=R]-R) 

![Image 6](blob:http://localhost/85d8b181a20aeb64a3afc2f1c39d2480)

All reactions:

50

6 comments

19 shares

Like

Comment

Man Nick

This is also why people shouldn’t ask chatbots to generate “10 ideas” or “10 examples,” given that you can get better performance from generating, say, 3 items at a time etc

*   [20h](https://www.facebook.com/0xSojalSec/posts/pfbid02xxBRLhGThCNxRkTe6DLz8c5F4DntJreE7Ggy87JczfzPRtAyXNdmQDUE811333H4l?comment_id=2176689433155350&__cft__[0]=AZa_yXFNZWe9CSmJvs8FxZ1a5FDgoOd9uihtmtOYccEw8vQAGCuJ4xIRnS-IySNr5Ut2ogofrZmv10jo7L5tk-G6U8yQLehun6wZKmigj50K5TLwdfUQx-vwoKhGENe5Oam8JAH0pK17YRxoHDP0MGtnAQGDTjLsqAjS8VJrEhA2CQ&__tn__=R]-R) 

[](https://www.facebook.com/brandon.painter.573?comment_id=Y29tbWVudDoxNTE2MDI5NTg2NzE4MTA2Xzk3MjkwNzE0MjAwMzA5MQ%3D%3D&__cft__[0]=AZa_yXFNZWe9CSmJvs8FxZ1a5FDgoOd9uihtmtOYccEw8vQAGCuJ4xIRnS-IySNr5Ut2ogofrZmv10jo7L5tk-G6U8yQLehun6wZKmigj50K5TLwdfUQx-vwoKhGENe5Oam8JAH0pK17YRxoHDP0MGtnAQGDTjLsqAjS8VJrEhA2CQ&__tn__=R]-R)

[Brandon Painter](https://www.facebook.com/brandon.painter.573?comment_id=Y29tbWVudDoxNTE2MDI5NTg2NzE4MTA2Xzk3MjkwNzE0MjAwMzA5MQ%3D%3D&__cft__[0]=AZa_yXFNZWe9CSmJvs8FxZ1a5FDgoOd9uihtmtOYccEw8vQAGCuJ4xIRnS-IySNr5Ut2ogofrZmv10jo7L5tk-G6U8yQLehun6wZKmigj50K5TLwdfUQx-vwoKhGENe5Oam8JAH0pK17YRxoHDP0MGtnAQGDTjLsqAjS8VJrEhA2CQ&__tn__=R]-R)

This research is old (2024) and it is extremely incorrect.

Opus 4.7 and ChatGPT 5.5 guidelines say the exact opposite of what this paper is sharing.

They call it “literal-following” so your prompts need to be as precise as possible with no ambiguity.

Do you notice a difference of ChatGPT 3.5 and 4 on the research graph; not ChatGPT 5.5 or Opus 4.7?

*   [15h](https://www.facebook.com/0xSojalSec/posts/pfbid02xxBRLhGThCNxRkTe6DLz8c5F4DntJreE7Ggy87JczfzPRtAyXNdmQDUE811333H4l?comment_id=972907142003091&__cft__[0]=AZa_yXFNZWe9CSmJvs8FxZ1a5FDgoOd9uihtmtOYccEw8vQAGCuJ4xIRnS-IySNr5Ut2ogofrZmv10jo7L5tk-G6U8yQLehun6wZKmigj50K5TLwdfUQx-vwoKhGENe5Oam8JAH0pK17YRxoHDP0MGtnAQGDTjLsqAjS8VJrEhA2CQ&__tn__=R]-R) 

1

![Image 7](blob:http://localhost/85d8b181a20aeb64a3afc2f1c39d2480)

Patrick Hampton

This is why a concentrated prompt is better than a long winded one. Context. We found while build on top on context the LLM preferred simplicity to steer it.

*   [21h](https://www.facebook.com/0xSojalSec/posts/pfbid02xxBRLhGThCNxRkTe6DLz8c5F4DntJreE7Ggy87JczfzPRtAyXNdmQDUE811333H4l?comment_id=2118898505619573&__cft__[0]=AZa_yXFNZWe9CSmJvs8FxZ1a5FDgoOd9uihtmtOYccEw8vQAGCuJ4xIRnS-IySNr5Ut2ogofrZmv10jo7L5tk-G6U8yQLehun6wZKmigj50K5TLwdfUQx-vwoKhGENe5Oam8JAH0pK17YRxoHDP0MGtnAQGDTjLsqAjS8VJrEhA2CQ&__tn__=R]-R) 

[](https://www.facebook.com/KhaoticGamingllc.tech?comment_id=Y29tbWVudDoxNTE2MDI5NTg2NzE4MTA2XzEzNjA2MzM3MTI1NTYwMjY%3D&__cft__[0]=AZa_yXFNZWe9CSmJvs8FxZ1a5FDgoOd9uihtmtOYccEw8vQAGCuJ4xIRnS-IySNr5Ut2ogofrZmv10jo7L5tk-G6U8yQLehun6wZKmigj50K5TLwdfUQx-vwoKhGENe5Oam8JAH0pK17YRxoHDP0MGtnAQGDTjLsqAjS8VJrEhA2CQ&__tn__=R]-R)

[Khaotic Gaming Steven Britt](https://www.facebook.com/KhaoticGamingllc.tech?comment_id=Y29tbWVudDoxNTE2MDI5NTg2NzE4MTA2XzEzNjA2MzM3MTI1NTYwMjY%3D&__cft__[0]=AZa_yXFNZWe9CSmJvs8FxZ1a5FDgoOd9uihtmtOYccEw8vQAGCuJ4xIRnS-IySNr5Ut2ogofrZmv10jo7L5tk-G6U8yQLehun6wZKmigj50K5TLwdfUQx-vwoKhGENe5Oam8JAH0pK17YRxoHDP0MGtnAQGDTjLsqAjS8VJrEhA2CQ&__tn__=R]-R)

yeah they made the shift some time back and proceeding prompts compression context tokens its a whole arse thing why i abandoned neural networks lol or one of the reasons

*   [1d](https://www.facebook.com/0xSojalSec/posts/pfbid02xxBRLhGThCNxRkTe6DLz8c5F4DntJreE7Ggy87JczfzPRtAyXNdmQDUE811333H4l?comment_id=1360633712556026&__cft__[0]=AZa_yXFNZWe9CSmJvs8FxZ1a5FDgoOd9uihtmtOYccEw8vQAGCuJ4xIRnS-IySNr5Ut2ogofrZmv10jo7L5tk-G6U8yQLehun6wZKmigj50K5TLwdfUQx-vwoKhGENe5Oam8JAH0pK17YRxoHDP0MGtnAQGDTjLsqAjS8VJrEhA2CQ&__tn__=R]-R) 

[](https://www.facebook.com/people/Grunt-Worker/pfbid02dYDxdBx4Cgt181G32cUVhkEx69QQLmUStSwUjiHVfc7No33hcVrHZThL8N6cHPSol/?comment_id=Y29tbWVudDoxNTE2MDI5NTg2NzE4MTA2XzMyMTA5NDg0NTkxMDc0ODc%3D&__cft__[0]=AZa_yXFNZWe9CSmJvs8FxZ1a5FDgoOd9uihtmtOYccEw8vQAGCuJ4xIRnS-IySNr5Ut2ogofrZmv10jo7L5tk-G6U8yQLehun6wZKmigj50K5TLwdfUQx-vwoKhGENe5Oam8JAH0pK17YRxoHDP0MGtnAQGDTjLsqAjS8VJrEhA2CQ&__tn__=R]-R)

[Grunt Worker](https://www.facebook.com/people/Grunt-Worker/pfbid02dYDxdBx4Cgt181G32cUVhkEx69QQLmUStSwUjiHVfc7No33hcVrHZThL8N6cHPSol/?comment_id=Y29tbWVudDoxNTE2MDI5NTg2NzE4MTA2XzMyMTA5NDg0NTkxMDc0ODc%3D&__cft__[0]=AZa_yXFNZWe9CSmJvs8FxZ1a5FDgoOd9uihtmtOYccEw8vQAGCuJ4xIRnS-IySNr5Ut2ogofrZmv10jo7L5tk-G6U8yQLehun6wZKmigj50K5TLwdfUQx-vwoKhGENe5Oam8JAH0pK17YRxoHDP0MGtnAQGDTjLsqAjS8VJrEhA2CQ&__tn__=R]-R)

[![Image 8: May be an image of text that says 'If you can't explain it simply, you don't understand it well enough. -Albert Einstein'](https://scontent-sof1-2.xx.fbcdn.net/v/t39.30808-6/699397782_969775182129373_8552420239728899492_n.jpg?_nc_cat=109&ccb=1-7&_nc_sid=bd9a62&_nc_ohc=zW3YahFzLzwQ7kNvwGt4-yA&_nc_oc=AdqyCV1eN7Sx4To8vM7YpSjjwqncSVXpEVOccnYVuQaa_hGSYUBu_5nacNx7-SroffNBn1-qPevSp19jIZ50HIZq&_nc_zt=23&_nc_ht=scontent-sof1-2.xx&_nc_gid=3eY2yCDDBim0Nvv71aU6bw&_nc_ss=7b289&oh=00_Af6mM4X_IrwSedP5JzYh3JxCk-Ns3D7XvijnVdp82k0-UQ&oe=6A0B940F)](https://www.facebook.com/photo.php?fbid=969775178796040&set=p.969775178796040&type=3&__cft__[0]=AZa_yXFNZWe9CSmJvs8FxZ1a5FDgoOd9uihtmtOYccEw8vQAGCuJ4xIRnS-IySNr5Ut2ogofrZmv10jo7L5tk-G6U8yQLehun6wZKmigj50K5TLwdfUQx-vwoKhGENe5Oam8JAH0pK17YRxoHDP0MGtnAQGDTjLsqAjS8VJrEhA2CQ&__tn__=R]-R)

*   [17h](https://www.facebook.com/0xSojalSec/posts/pfbid02xxBRLhGThCNxRkTe6DLz8c5F4DntJreE7Ggy87JczfzPRtAyXNdmQDUE811333H4l?comment_id=3210948459107487&__cft__[0]=AZa_yXFNZWe9CSmJvs8FxZ1a5FDgoOd9uihtmtOYccEw8vQAGCuJ4xIRnS-IySNr5Ut2ogofrZmv10jo7L5tk-G6U8yQLehun6wZKmigj50K5TLwdfUQx-vwoKhGENe5Oam8JAH0pK17YRxoHDP0MGtnAQGDTjLsqAjS8VJrEhA2CQ&__tn__=R]-R)
