Title: Evidence Lab: An Open-Source Document Processing and Information Retrieval System to Accelerate…

URL Source: https://medium.com/@astrobagel/evidence-lab-a-free-open-source-document-processing-and-information-retrieval-system-to-accelerate-fc50fa03c226

Published Time: 2026-02-19T07:11:54Z

Markdown Content:
# Evidence Lab: An Open-Source Document Processing and Information Retrieval System to Accelerate Exploring Documents with AI | by Matthew Harris | Data Science Collective | Medium

[Sitemap](https://medium.com/sitemap/sitemap.xml)

[Open in app](https://play.google.com/store/apps/details?id=com.medium.reader&referrer=utm_source%3DmobileNavBar&source=post_page---top_nav_layout_nav-----------------------------------------)

Sign up

[Sign in](https://medium.com/m/signin?operation=login&redirect=https%3A%2F%2Fmedium.com%2Fdata-science-collective%2Fevidence-lab-a-free-open-source-document-processing-and-information-retrieval-system-to-accelerate-fc50fa03c226&source=post_page---top_nav_layout_nav-----------------------global_nav------------------)

[](https://medium.com/?source=post_page---top_nav_layout_nav-----------------------------------------)

Get app

[Write](https://medium.com/m/signin?operation=register&redirect=https%3A%2F%2Fmedium.com%2Fnew-story&source=---top_nav_layout_nav-----------------------new_post_topnav------------------)

[Search](https://medium.com/search?source=post_page---top_nav_layout_nav-----------------------------------------)

Sign up

[Sign in](https://medium.com/m/signin?operation=login&redirect=https%3A%2F%2Fmedium.com%2Fdata-science-collective%2Fevidence-lab-a-free-open-source-document-processing-and-information-retrieval-system-to-accelerate-fc50fa03c226&source=post_page---top_nav_layout_nav-----------------------global_nav------------------)

![Image 1](https://miro.medium.com/v2/resize:fill:64:64/1*dmbNkD5D-u45r44go_cf0g.png)

## [Data Science Collective](https://medium.com/data-science-collective?source=post_page---publication_nav-8993e01dcfd3-fc50fa03c226---------------------------------------)

·

[![Image 2: Data Science Collective](https://miro.medium.com/v2/resize:fill:76:76/1*0nV0Q-FBHj94Kggq00pG2Q.jpeg)](https://medium.com/data-science-collective?source=post_page---post_publication_sidebar-8993e01dcfd3-fc50fa03c226---------------------------------------)
Advice, insights, and ideas from the Medium data science community

# Evidence Lab: An Open-Source Document Processing and Information Retrieval System to Accelerate Exploring Documents with AI

[![Image 3: Matthew Harris](https://miro.medium.com/v2/resize:fill:64:64/1*SQpPIBppBtQGfoSP_sAeaQ.png)](https://medium.com/@astrobagel?source=post_page---byline--fc50fa03c226---------------------------------------)

[Matthew Harris](https://medium.com/@astrobagel?source=post_page---byline--fc50fa03c226---------------------------------------)

8 min read

·

Feb 19, 2026

[](https://medium.com/m/signin?actionUrl=https%3A%2F%2Fmedium.com%2F_%2Fvote%2Fdata-science-collective%2Ffc50fa03c226&operation=register&redirect=https%3A%2F%2Fmedium.com%2Fdata-science-collective%2Fevidence-lab-a-free-open-source-document-processing-and-information-retrieval-system-to-accelerate-fc50fa03c226&user=Matthew+Harris&userId=4a2cd25b8ff9&source=---header_actions--fc50fa03c226---------------------clap_footer------------------)

--

3

[](https://medium.com/m/signin?actionUrl=https%3A%2F%2Fmedium.com%2F_%2Fbookmark%2Fp%2Ffc50fa03c226&operation=register&redirect=https%3A%2F%2Fmedium.com%2Fdata-science-collective%2Fevidence-lab-a-free-open-source-document-processing-and-information-retrieval-system-to-accelerate-fc50fa03c226&source=---header_actions--fc50fa03c226---------------------bookmark_footer------------------)

[Listen](https://medium.com/m/signin?actionUrl=https%3A%2F%2Fmedium.com%2Fplans%3Fdimension%3Dpost_audio_button%26postId%3Dfc50fa03c226&operation=register&redirect=https%3A%2F%2Fmedium.com%2Fdata-science-collective%2Fevidence-lab-a-free-open-source-document-processing-and-information-retrieval-system-to-accelerate-fc50fa03c226&source=---header_actions--fc50fa03c226---------------------post_audio_button------------------)

Share

TL;DR

_Evidence Lab is a free, open-source platform that provides a document-processing pipeline, search, and AI-powered information-discovery tools. The aim is to provide a quick, cost-effective way to get your documents processed and searchable so you can focus on AI work. The full pipeline can run on a desktop computer, processing 20,000 thirty-page documents in about a week for less than $200 on a Mac mini. It’s not perfect, but Evidence Lab aims to strike a balance between speed, cost, and effectiveness while remaining extensible enough to improve over time. The platform demo has been deployed online (_[_evidencelab.ai_](https://evidencelab.ai/)_) and configured with approximately 18,500 publicly available United Nations humanitarian evaluation reports. You can access the code_[_here_](https://github.com/dividor/evidencelab)_._

**UPDATE (Mar 17th 2026):** Evidence Lab v1.1.0 is now released. This includes user management, AI assistants, improved security compliance and better documentation. Watch the repo [here](https://github.com/dividor/evidencelab) for more info!

**UPDATE (Mar 29th 2026):**Evidence Lab v1.2.0 adds an integrated MCP and A2A server, with Oauth and API key authentication, so that evidence lab can be used on platforms such as Claude, ChatGPT, and with AI agent teams. See [here](https://github.com/dividor/evidencelab/releases) for release notes, and [evidencelab.ai](https://evidencelab.ai/) to try things out.

## The Problem

If you have read my [previous blog posts](https://medium.com/@astrobagel), you will find they explore techniques for using AI with documents, from running [STORM on local documents](https://medium.com/data-science/running-the-storm-ai-research-system-with-your-local-documents-e413ea2ae064) to building [AI research interfaces](https://medium.com/data-science-collective/using-ai-to-develop-a-user-interface-for-the-co-storm-ai-research-algorithm-5b5d0a02f0c7). A recurring theme in all of this work is that before you can do anything interesting with documents and AI, they have to be processed into a form that AI understands.

This usually requires parsing of PDFs (which is harder than it sounds, even in these heady days of AI), extracting structure, chunking the text sensibly, and indexing everything for search in some form, which ultimately powers AI knowledge retrieval. These days, this is possible in a few lines of code, but a quick approach will often lead to parsing errors. LLMs are quite forgiving of these, but as soon as you have to show the text to a human — for example, a text excerpt associated with a factual claim the LLM is making, which is quite common — things get tricky.

Humans don’t like messy parsing artifacts. They get quite grumpy about it.

Another recurring requirement in many AI knowledge-retrieval projects is a solid user interface. Something more professional than the quick data science-focused libraries can offer, that works on mobile and looks good enough to show to a manager or executive.

Each project has different requirements, and the above may not always apply, but many share the same foundational elements users want: document previews, in-document search, proper citation management, deep linking, filtering, metadata, tagging, document summarization, semantic text highlighting, document statistics, and more.

Rather than building the same things repeatedly, I wondered whether it would be possible to develop a reusable platform that captures these core requirements. A solid foundation for experimenting with AI retrieval techniques without having to start from scratch every time.

That’s what Evidence Lab tries to be.

## Philosophy: Fast, Cheap, and Extensible

Evidence Lab grew out of research work for this blog, and the key design principles are:

**Runs on a desktop** — the full pipeline can process 20,000 30-page documents in a week for less than $200.

**Configurable** — point it at a folder of PDFs and configure via a single `config.json`.

**Supports progressive complexity** — start with simple parsing and layer on richer features (image annotation, reranking) later without re-processing.

**Model-agnostic** — supports both open-source and proprietary embedding and LLM models. The `config.json` defines which models to use, and you can index with multiple embedding models simultaneously to compare retrieval quality in the UI.

**Observable** — built-in tools for monitoring pipeline progress and exploring AI retrieval quality. When something goes wrong (and it will), you need to be able to see what happened.

## The Processing Pipeline

Press enter or click to view image in full size

![Image 4](https://medium.com/@astrobagel/evidence-lab-a-free-open-source-document-processing-and-information-retrieval-system-to-accelerate-fc50fa03c226)

The pipeline takes documents through several stages, managed by a single `orchestrator.py`. Point it at a folder of PDFs, each with a companion metadata JSON file, edit a single`config.json` and the orchestrator handles everything else.

## Parsing

The parser uses [Docling](https://github.com/DS4SD/docling) for document understanding, extracting the hierarchical structure of each document, like headers, sections, and paragraphs, rather than just flat text. It identifies images, tables, and figures and saves them as distinct assets. There’s a fair bit of post-processing involved: inferring heading hierarchy using font size and numbering heuristics, falling back to [PyMuPDF](https://github.com/pymupdf/PyMuPDF) bookmarks when Docling’s table of contents looks incomplete, identifying footnote superscripts through geometric analysis, and cleaning up the encoding artifacts that inevitably appear in PDF extraction.

This process still results in some parsing issues and could be improved by using powerful LLMs. However, the aim of Evidence Lab is to process reasonable volumes of documents (~20,000) at low cost, so there’s the balance I mentioned above.

## Chunking

The chunker transforms raw, parsed text into searchable excerpts, respecting semantic boundaries rather than simply splitting by token count. When a chunk contains a citation marker, like`[12]`, the chunker scans the entire document for the corresponding footnote text and appends it to that chunk. This means that a section referencing "See Reference 12" also includes the full text of Reference 12, which improves search results quality.

The chunker also captures a bounding box for each text chunk, which is key for downstream text highlighting. People get very grumpy when they have to scan a page to figure out which bit of text an AI response relates to.

## Summarization

Document summaries are generated using a MapReduce approach. The system first searches for sections with titles such as ‘Executive Summary’ or ‘Abstract’ within the document structure. If those aren’t available, it splits the document into chunks, clusters them by semantic similarity, finds representative chunks from each cluster’s centroid, and summarizes those. For more details about the summarization technique, please refer to a [previous blog post](https://medium.com/data-science-collective/a-low-cost-pipeline-for-generating-abstracts-of-humanitarian-evaluation-reports-4efe231cd4ea).

## Tagging

Knowing the _type_ of section text is useful, for example, in helping users filter out certain sections of documents. The tagger classifies every chunk into a taxonomy — `findings`, `methodology`, `executive_summary`, and so on — using a hybrid approach that combines deterministic keyword rules with LLM-based classification for ambiguous cases.

The system also supports configurable document-level taxonomies defined in `config.json`. For example, classifying documents against the United [Nations Sustainable Development Goals (SDGs)](https://sdgs.un.org/goals). This is performed by analyzing the document summary with an LLM and storing the results as faceted tags in the search index.

## Indexing

Vectors are stored in a [Qdrant](https://qdrant.tech/) database with multiple vectors per chunk to support different retrieval strategies — dense semantic vectors (defaulting to `multilingual-e5-large`, with support for Azure Foundry models) and sparse BM25 keyword vectors for exact term matching. The system is designed to switch embedding backends via the user interface, supporting both open-source models from Hugging Face and proprietary models.

Alongside the vector database is a Postgres ‘sidecar’ database for storing technical information and the text associated with each chunk. This is to reduce Qdrant's memory footprint so it can run in-memory for faster search retrieval on a host with modest resources.

## The User Interface

Press enter or click to view image in full size

![Image 5](https://medium.com/@astrobagel/evidence-lab-a-free-open-source-document-processing-and-information-retrieval-system-to-accelerate-fc50fa03c226)

The user interface includes dropdown menus to select from the configured datasets and the suite of models to experiment with.

Search uses a hybrid approach, combining semantic and keyword search via [Reciprocal Rank Fusion (RRF)](https://www.elastic.co/docs/reference/elasticsearch/rest-apis/reciprocal-rank-fusion). Additionally, there’s optional reranking, with support for [Cohere Rerank](https://docs.cohere.com/docs/rerank) and [Jina Reranker](https://huggingface.co/jinaai/jina-reranker-v3). The user interface provides control of various parameters, such as the blend between hybrid and keyword matching and field boosting for entities like country, which can be useful in some contexts.

Semantic Highlighting highlights relevant phrases in result snippets, which many users prefer to see in search results and AI-generated text. These are generated in the user interface at runtime by LLM as the user scrolls through results.

Document Preview is available on any search result and includes an in-document semantic search (rather than the typical PDF keyword search).

Translation of search results and AI summary is supported. To save costs, this is done on demand, with a drop-down on assets where the user can translate content.

Heatmapper is an experimental feature for tracking trends across documents. It generates a grid showing search results for combinations of document attributes — for example, the number of documents by type published each year, or search hits by query across organizations. Another way to think of it is as a grid search, something that comes up a bit in document evidence mining. You can drill down into the underlying content and export to Excel for offline analysis.

Press enter or click to view image in full size

![Image 6](https://medium.com/@astrobagel/evidence-lab-a-free-open-source-document-processing-and-information-retrieval-system-to-accelerate-fc50fa03c226)

Pipeline provides an overview of the document-processing pipeline, which is useful when handling tens of thousands of documents.

Press enter or click to view image in full size

![Image 7](https://medium.com/@astrobagel/evidence-lab-a-free-open-source-document-processing-and-information-retrieval-system-to-accelerate-fc50fa03c226)

## The Demo: 18,500 UN Humanitarian Evaluation Reports

Online [Evidence Lab](https://evidencelab.ai/) has been populated with about 18,500 United Nations humanitarian evaluation reports from 30+ agencies sourced from the amazing [United Nations Evaluation Group (UNEG)](https://www.unevaluation.org/). These documents cover everything from food security programs to disaster response to education initiatives worldwide.

**Please note:**_Evidence Lab is not affiliated with or endorsed by the United Nations. The inclusion of these documents is solely for research, testing, and demonstration purposes._

More datasets will be added soon!

## Getting Started

If you’d like to try Evidence Lab with your own documents, the quickest way is:

1.   Clone the [repo](https://github.com/dividor/evidencelab) and copy `.env.example` to `.env`
2.   Edit `config.json` to define your data sources, field mappings, and taxonomies
3.   Add your PDFs and metadata JSON files under `data/<data_subdir>/pdfs/<organization>/<year>/`
4.   Start the environment with`docker compose up -d --build`
5.   Run the pipeline

docker compose exec pipeline \

 python -m pipeline.orchestrator --data-source your_source --skip-download 
6. Open `http://localhost:3000` and start exploring!

## What’s Next

Evidence Lab will add new datasets and features in the coming year, starting with an MCP server to support integration with AI platforms, including [ChatGPT](https://chatgpt.com/) and [Claude](https://claude.ai/new).

Watch this space!

If you would like to have your public documents added to Evidence Lab for research or contribute to the project, please contact [evidencelab@astrobagel.com](mailto:evidencelab@astrobagel.com).

You can find the open-source code [here](https://github.com/dividor/evidencelab) and access Evidence Lab online at [evidencelab.ai](https://evidencelab.ai/).

_Unless otherwise noted, all images are by the author._

[AI](https://medium.com/tag/ai?source=post_page-----fc50fa03c226---------------------------------------)

[Data Science](https://medium.com/tag/data-science?source=post_page-----fc50fa03c226---------------------------------------)

[United Nations](https://medium.com/tag/united-nations?source=post_page-----fc50fa03c226---------------------------------------)

[Knowledge Management](https://medium.com/tag/knowledge-management?source=post_page-----fc50fa03c226---------------------------------------)

[Humanitarian](https://medium.com/tag/humanitarian?source=post_page-----fc50fa03c226---------------------------------------)

[](https://medium.com/m/signin?actionUrl=https%3A%2F%2Fmedium.com%2F_%2Fvote%2Fdata-science-collective%2Ffc50fa03c226&operation=register&redirect=https%3A%2F%2Fmedium.com%2Fdata-science-collective%2Fevidence-lab-a-free-open-source-document-processing-and-information-retrieval-system-to-accelerate-fc50fa03c226&user=Matthew+Harris&userId=4a2cd25b8ff9&source=---footer_actions--fc50fa03c226---------------------clap_footer------------------)

--

[](https://medium.com/m/signin?actionUrl=https%3A%2F%2Fmedium.com%2F_%2Fvote%2Fdata-science-collective%2Ffc50fa03c226&operation=register&redirect=https%3A%2F%2Fmedium.com%2Fdata-science-collective%2Fevidence-lab-a-free-open-source-document-processing-and-information-retrieval-system-to-accelerate-fc50fa03c226&user=Matthew+Harris&userId=4a2cd25b8ff9&source=---footer_actions--fc50fa03c226---------------------clap_footer------------------)

--

3

[](https://medium.com/m/signin?actionUrl=https%3A%2F%2Fmedium.com%2F_%2Fbookmark%2Fp%2Ffc50fa03c226&operation=register&redirect=https%3A%2F%2Fmedium.com%2Fdata-science-collective%2Fevidence-lab-a-free-open-source-document-processing-and-information-retrieval-system-to-accelerate-fc50fa03c226&source=---footer_actions--fc50fa03c226---------------------bookmark_footer------------------)

[![Image 8: Data Science Collective](https://miro.medium.com/v2/resize:fill:96:96/1*0nV0Q-FBHj94Kggq00pG2Q.jpeg)](https://medium.com/data-science-collective?source=post_page---post_publication_info--fc50fa03c226---------------------------------------)

[![Image 9: Data Science Collective](https://miro.medium.com/v2/resize:fill:128:128/1*0nV0Q-FBHj94Kggq00pG2Q.jpeg)](https://medium.com/data-science-collective?source=post_page---post_publication_info--fc50fa03c226---------------------------------------)

## [Published in Data Science Collective](https://medium.com/data-science-collective?source=post_page---post_publication_info--fc50fa03c226---------------------------------------)

[916K followers](https://medium.com/data-science-collective/followers?source=post_page---post_publication_info--fc50fa03c226---------------------------------------)

·[Last published 2 days ago](https://medium.com/data-science-collective/when-cosine-and-dot-product-are-not-enough-real-stories-of-vector-search-with-euclidean-aed65ee29156?source=post_page---post_publication_info--fc50fa03c226---------------------------------------)

Advice, insights, and ideas from the Medium data science community

[![Image 10: Matthew Harris](https://miro.medium.com/v2/resize:fill:96:96/1*SQpPIBppBtQGfoSP_sAeaQ.png)](https://medium.com/@astrobagel?source=post_page---post_author_info--fc50fa03c226---------------------------------------)

[![Image 11: Matthew Harris](https://miro.medium.com/v2/resize:fill:128:128/1*SQpPIBppBtQGfoSP_sAeaQ.png)](https://medium.com/@astrobagel?source=post_page---post_author_info--fc50fa03c226---------------------------------------)

## [Written by Matthew Harris](https://medium.com/@astrobagel?source=post_page---post_author_info--fc50fa03c226---------------------------------------)

[656 followers](https://medium.com/@astrobagel/followers?source=post_page---post_author_info--fc50fa03c226---------------------------------------)

·[38 following](https://medium.com/@astrobagel/following?source=post_page---post_author_info--fc50fa03c226---------------------------------------)

Matthew is Director of AI and Innovation at the Program Integrity Alliance and an AI consultant at the World Food Program.

## Responses (3)

[](https://policy.medium.com/medium-rules-30e5502c4eb4?source=post_page---post_responses--fc50fa03c226---------------------------------------)

See all responses

[Help](https://help.medium.com/hc/en-us?source=post_page-----fc50fa03c226---------------------------------------)

[Status](https://status.medium.com/?source=post_page-----fc50fa03c226---------------------------------------)

[About](https://medium.com/about?autoplay=1&source=post_page-----fc50fa03c226---------------------------------------)

[Careers](https://medium.com/jobs-at-medium/work-at-medium-959d1a85284e?source=post_page-----fc50fa03c226---------------------------------------)

[Press](mailto:pressinquiries@medium.com)

[Blog](https://blog.medium.com/?source=post_page-----fc50fa03c226---------------------------------------)

[Privacy](https://policy.medium.com/medium-privacy-policy-f03bf92035c9?source=post_page-----fc50fa03c226---------------------------------------)

[Rules](https://policy.medium.com/medium-rules-30e5502c4eb4?source=post_page-----fc50fa03c226---------------------------------------)

[Terms](https://policy.medium.com/medium-terms-of-service-9db0094a1e0f?source=post_page-----fc50fa03c226---------------------------------------)

[Text to speech](https://speechify.com/medium?source=post_page-----fc50fa03c226---------------------------------------)
