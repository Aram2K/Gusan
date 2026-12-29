# Gusan model benchmark

How the AI models used by [Gusan](https://gusan.aibuben.xyz), and others we tried, do on the same tests. ● = in Gusan today. **Bold** = best.

Last run: 2026-12-29. Every score is in [scores.json](scores.json), older runs included.

## Speech, everyday talk

Mistakes in 100 words, and how long a short dictation takes to come back. 61 clips of generated voices, all but one in English.

| Model | Maker | Mistakes | Wait | An hour costs |
| :-- | --: | --: | --: | --: |
| Scribe v3 ● | ElevenLabs | 2.0 | 0.38 s | $0.20 |
| GPT-4o Transcribe ● | OpenAI | 2.4 | 0.51 s | $0.36 |
| GPT-4o mini Transcribe ● | OpenAI | 2.6 | 0.42 s | $0.18 |
| GPT Transcribe ● | OpenAI | 3.1 | 0.47 s | $0.27 |
| Solaria 3 ● | Gladia | 3.3 |  | €0.17 |
| Voxtral Small 3.1 | Mistral | 3.3 | 0.55 s | $0.24 |
| Parakeet v2 | NVIDIA, open, on your own computer | 3.5 |  | free |
| Scribe v2 | ElevenLabs | 3.5 | 0.37 s | $0.20 |
| Voxtral Mini 3.1 | Mistral | 4.0 | 0.28 s | $0.21 |
| Ink Preview | Cartesia | 4.6 |  |  |
| Voxtral Mini ● | Mistral | 4.8 | 0.30 s |  |
| Ink Whisper ● | Cartesia | 5.3 | 0.23 s |  |
| Ink 2 | Cartesia | 5.3 |  | $0.40 |
| Whisper Large v3 Turbo ● | OpenAI, open, on your own computer | 5.5 |  | free |
| Solaria-1 ● | Gladia | 5.7 |  | €0.28 |
| Whisper Base ● | OpenAI, open, on your own computer | 11.0 |  | free |

## Speech, by language

Mistakes in 100 words on [FLEURS](https://huggingface.co/datasets/google/fleurs): real people reading aloud (letters for Chinese and Japanese). 16 clips a language, 60 for Armenian: differences under about 3 mean little. Empty: the model does not take the language; can't: more than 60 wrong.

| Language | GigaAM Multilingual v2 ● | Scribe v3 ● | Scribe v2 | GPT Transcribe ● | GPT-4o Transcribe ● | Voxtral Mini ● | Solaria 3 ● | Solaria-1 ● | Ink Whisper ● |
| :-- | --: | --: | --: | --: | --: | --: | --: | --: | --: |
| English | 5.0 | 4.5 | 4.7 | 3.1 | **2.5** | 4.2 | 3.3 | 6.1 | 5.0 |
| French | 8.2 | 5.5 | **3.3** | 6.6 | 5.3 | 8.4 | 6.9 | 8.6 | 8.6 |
| German | 1.5 | 1.5 | 2.3 | 1.8 | **1.3** | 1.8 | 2.1 | 5.1 | 2.8 |
| Spanish | 2.4 | **1.1** | 2.7 | 1.6 | 2.1 | 1.9 | 3.5 | 2.7 | 2.9 |
| Italian | 2.6 | 3.1 | 2.8 | 2.3 | 2.6 | **2.1** | **2.1** | 3.1 | 2.3 |
| Portuguese | 6.3 | 2.8 | 4.2 | 3.7 | **2.6** | 3.0 | 4.2 | 2.8 | 3.7 |
| Dutch | 5.1 | 3.0 | 3.6 | **2.4** | 3.6 | 6.0 | 18.6 | 7.5 | 6.9 |
| Polish | 5.9 | **2.8** | 5.5 | 3.1 | **2.8** |  | 19.7 | 10.2 | 6.7 |
| Ukrainian |  | **1.4** | 3.1 | 3.8 | 3.1 |  |  | 4.9 | 6.2 |
| Russian | 2.6 | **2.0** | 3.3 | **2.0** | 2.3 | 4.9 | 5.5 | 6.2 | 6.5 |
| Armenian | **3.2** | 4.5 | 4.2 | 7.8 | 10.5 |  |  | 47.1 | 42.2 |
| Georgian | 6.3 | **5.6** | 7.0 | 17.4 | 31.1 |  |  | can't | can't |
| Turkish |  | **2.9** | 3.3 | 3.3 | **2.9** |  | 45.8 | 18.3 | 5.6 |
| Arabic |  | 3.8 | 3.8 | **3.5** | 4.4 | 6.8 | 7.1 | 8.0 | 8.3 |
| Persian |  | 6.3 | **6.1** | 8.4 | 7.7 |  | 28.0 | 29.3 | 27.7 |
| Hindi |  | 9.6 | 12.4 | **8.9** | 24.8 | 17.5 | 13.1 | 26.2 | 29.9 |
| Chinese |  | **5.5** | 6.8 | 6.1 | 6.8 | 7.6 | 5.9 | 8.8 | 7.9 |
| Japanese |  | **1.0** | 1.9 | 2.3 | 3.4 | 3.6 | 4.1 | 4.1 | 3.9 |
| Korean |  | **7.4** | 8.9 | 8.6 | 10.5 | 10.5 | 12.8 | 14.0 | 15.2 |

Seven more languages that GigaAM knows, 30 clips each. Only the difference in Tajik is sure. In Gusan, GigaAM reads Armenian, Azerbaijani, Kazakh, Kyrgyz, Tajik and Uzbek first; Scribe v3 takes over when it has no answer.

| Language | GigaAM Multilingual v2 ● | Scribe v3 ● |
| :-- | --: | --: |
| Romanian | 3.9 | **2.8** |
| Kazakh | **4.1** | 6.4 |
| Belarusian | 4.7 | **4.3** |
| Kyrgyz | **5.6** | 7.6 |
| Azerbaijani | **6.0** | 6.6 |
| Tajik | **7.0** | 8.6 |
| Uzbek | **7.3** | 7.5 |

## Armenian, with the open models

Mistakes in 100 words on 600 recordings of real people: 300 from FLEURS, 300 from [Common Voice](https://commonvoice.mozilla.org).

| Model | Runs | All | FLEURS | Common Voice |
| :-- | --: | --: | --: | --: |
| GigaAM Multilingual v2 ● | open, on a small graphics card | **4.5** | **4.4** | 4.8 |
| Scribe v3 ● | cloud | 5.6 | 4.9 | 7.5 |
| Scribe v2 | cloud | 6.5 | 5.6 | 9.0 |
| Lapillus-v2 with its language model | open, on your own computer | 8.3 | 9.6 | 4.7 |
| BuzzASR Armenian | open, on your own computer | 8.9 | 11.5 | **2.2** |
| Chepr 2 (int8) | open, on your own computer | 9.0 | 10.4 | 5.4 |
| Lapillus-v2 | open, on your own computer | 9.1 | 10.6 | 5.3 |
| NVIDIA FastConformer hy (int8) ● | open, on your own computer | 9.7 | 11.3 | 5.8 |
| GPT Transcribe ● | cloud | 10.9 | 9.9 | 13.5 |
| GPT-4o Transcribe ● | cloud | 14.9 | 10.9 | 25.1 |
| Whisper turbo Armenian (Chillarmo) | open, on your own computer | 16.9 | 18.1 | 13.7 |

The open models may have learned from part of these recordings: Common Voice above all, where they do much better than on FLEURS.

## Armenian that is harder

Mistakes in 100 words on 500 recordings, 100 of each kind: free speech in parliament, Western Armenian interviews, and stories in the Lori, Mush and Artsakh dialects. Old and new spelling count as the same.

| Model | Parliament | Lori | Western | Mush | Artsakh |
| :-- | --: | --: | --: | --: | --: |
| GigaAM Multilingual v2 ● | **10.2** | **26.7** | **46.2** | **46.5** | 62.7 |
| Scribe v3 ● | 12.4 | 34.0 | 49.4 | 53.1 | **62.2** |
| Scribe v2 | 15.6 | 43.2 | 50.9 | 59.7 | 67.2 |
| GPT Transcribe ● | 17.1 | 43.6 | 54.5 | 54.0 | 69.5 |
| Chepr 2 (int8) | 16.6 | 41.2 | 59.5 | 61.0 | 69.5 |
| Lapillus-v2 + language model | 15.1 | 45.8 | 57.5 | 64.8 | 70.6 |
| NVIDIA FastConformer hy (int8) ● | 20.8 | 46.4 | 59.2 | 69.3 | 72.9 |
| GPT-4o Transcribe ● | 31.5 | 57.6 | 79.6 | 79.2 | 81.8 |
| BuzzASR Armenian | 26.1 | 80.3 | 91.2 | 92.0 | 82.5 |
| Whisper turbo Armenian (Chillarmo) | 40.4 | 100+ | 85.6 | 100+ | 97.7 |


Dialects have no agreed spelling and the recordings start and stop in the middle of a sentence, so every number here is too high. Compare the models with each other. With 100 recordings a kind, differences under about 5 mean little.

## Armenian with English words in it

What happens to 100 English words, names and abbreviations inside Armenian sentences. 164 of them, in 151 recordings from parliament.

| Model | In English letters | In Armenian letters, readable | Lost |
| :-- | --: | --: | --: |
| GigaAM Multilingual v2 ● | 72 | 21 | 7 |
| Scribe v3 ● | 40 | 56 | 4 |
| NVIDIA FastConformer hy (int8) ● | 0 | 84 | 16 |
| Chepr 2 (int8) | 0 | 82 | 18 |

## Finishing a dictation

“Dot com”, spelled names, “Tuesday, no, Friday”: 510 sentences, in how many the text comes out as meant, and how many ordinary sentences stay untouched.

| Model | Right | Left alone | Time |
| :-- | --: | --: | --: |
| Mistral 5 Flash | 80% | 98% | 0.96 s |
| DeepSeek V4.1 Flash ● | 77% | 98% | 0.39 s |
| DeepSeek V4.1 Flash Fast ● | 77% | 98% | 0.36 s |
| GPT-6 Luna | 74% | 99% | 0.95 s |
| GPT-5.4 mini ● | 72% | 99% | 0.86 s |
| Claude Haiku 5.5 ● | 71% | 99% | 0.45 s |
| Mistral Small ● | 70% | 99% | 0.39 s |
| GPT-5.4 nano ● | 55% | 99% | 0.84 s |
| Gusan's rules, no AI | 48% | 99% |  |
| Nothing done | 15% | 100% |  |

## Doing what was asked

24 spoken requests (write, translate, shorten, list) with one right answer each.

| Model | Right | Finished in | A million tokens, in / out |
| :-- | --: | --: | --: |
| DeepSeek V4.1 Flash Fast ● | 100% | 0.46 s | $0.50 / $2.00 |
| DeepSeek V4.1 Flash ● | 100% | 0.61 s |  |
| Claude Haiku 5.5 ● | 100% | 0.81 s | $0.10 / $0.50 |
| GPT-5.4 nano ● | 100% | 0.94 s | $0.20 / $1.25 |
| Mistral 5 Flash | 100% | 1.29 s | $0.21 / $0.60 |
| GPT-5.4 mini ● | 96% | 0.95 s | $0.75 / $4.50 |
| GPT-6 Luna | 96% | 1.01 s | $0.10 / $0.50 |
| Mistral Small ● | 88% | 0.62 s | $0.15 / $0.60 |

## Questions about a meeting

31 questions about 6 made-up meetings: how many answers are right, when the first word shows and when the answer is complete.

| Model | Right | First word | Complete | 1,000 answers cost |
| :-- | --: | --: | --: | --: |
| DeepSeek V4.1 Flash Fast ● | 100% | 0.34 s | 0.41 s | $2.69 |
| Mistral Small ● | 100% | 0.33 s | 0.50 s | $0.80 |
| DeepSeek V4.1 Flash ● | 100% | 0.47 s | 0.69 s |  |
| GPT-5.4 mini ● | 100% | 0.60 s | 0.75 s | $3.81 |
| GPT-6 Luna | 100% | 0.55 s | 0.76 s | $0.50 |
| Claude Haiku 5.5 ● | 100% | 0.57 s | 0.93 s | $0.78 |
| GPT-4.1 ● | 100% | 0.67 s | 1.13 s | $10.07 |
| Claude Sonnet 5.5 ● | 100% | 0.73 s | 1.83 s | $16.25 |
| Mistral 5 Flash | 97% | 0.90 s | 1.19 s | $1.10 |
| GPT-5.4 nano ● | 94% | 0.43 s | 0.67 s | $1.03 |

## Meeting notes

Notes of the same 6 meetings: how many of the key points (decisions, tasks, numbers, open questions) are in them, and how long until they are done.

| Model | Key points kept | Done in | 100 notes cost |
| :-- | --: | --: | --: |
| DeepSeek V4.1 Flash Fast ● | 100% | 2.8 s | $0.48 |
| DeepSeek V4.1 Flash ● | 100% | 7.0 s |  |
| GPT-6 Luna | 100% | 7.9 s | $0.10 |
| Claude Sonnet 5.5 ● | 100% | 10.3 s | $3.03 |
| GPT-5.4 mini ● | 98% | 5.1 s | $0.78 |
| Claude Haiku 5.5 ● | 98% | 6.0 s | $0.15 |
| Mistral Small ● | 98% | 6.6 s | $0.13 |
| GPT-4.1 ● | 96% | 11.4 s | $1.81 |
| GPT-5.4 nano ● | 93% | 6.8 s | $0.24 |

## Knowing when to search the web

783 public questions: does it search when the answer needs the web, and leave it alone when not.

| Decided by | Searches when needed | Leaves it alone | Time |
| :-- | --: | --: | --: |
| Word rules + GPT-5.4 nano (how Gusan did it before) | 70% | 78% | 0.54 s |
| DeepSeek V4.1 Flash Fast | 90% | 84% | 0.37 s |
| GPT-5.4 nano | 77% | 82% | 0.49 s |
| Claude Haiku 5.5 | 94% | 84% | 0.92 s |

## How it is measured

- Every model gets the same clip or the same request, once, with its normal settings. Thinking is switched off where it can be.
- Mistakes = words wrong, missing or added, in 100 words. Capitals and punctuation are not counted.
- GigaAM skips words after a pause. We read each recording twice with it, whole and cut at its pauses, and keep the fuller text.
- Times are what Gusan's server waits, the middle one of all the requests. They change with the hour.
- Prices are the makers' own list prices on 2026-12-25, without discounts. Costs of answers and notes use the tokens each model really used here. Empty: no public price found.
- “Everyday talk”, the dictations, requests and meetings are our own material, written for this test. Small sets: read them as a direction, not as proof.
- We make Gusan, so check us: the public sets below are open to everyone.

## Test material

| Set | Used for | Licence |
| :-- | --: | --: |
| [FLEURS](https://huggingface.co/datasets/google/fleurs), Google | speech by language, Armenian | CC BY 4.0 |
| [Common Voice](https://commonvoice.mozilla.org), Mozilla | Armenian | CC0 |
| [Western Armenian](https://huggingface.co/datasets/CAST-ML/mwa_hy), ReRooted and CAST-ML | harder Armenian | CC BY 4.0 |
| [Lori](https://huggingface.co/datasets/CAST-ML/lori_hy) and [Mush](https://huggingface.co/datasets/CAST-ML/mush_hy), CAST-ML | harder Armenian | CC BY 4.0 |
| [Artsakh](https://huggingface.co/datasets/DALiH-ANR/artsakh_hy), DALiH | harder Armenian | CC BY-NC 4.0 |
| [WorldSpeech](https://huggingface.co/datasets/disco-eth/WorldSpeech), DISCO | harder Armenian | CC BY-NC 4.0 |
| [Search Arena](https://huggingface.co/datasets/lmarena-ai/search-arena-24k), LMArena | web search | CC BY 4.0 |
| [FreshQA](https://github.com/freshllms/freshqa), Google | web search | Apache 2.0 |
| [Dolly 15k](https://huggingface.co/datasets/databricks/databricks-dolly-15k), Databricks | web search | CC BY-SA 3.0 |
