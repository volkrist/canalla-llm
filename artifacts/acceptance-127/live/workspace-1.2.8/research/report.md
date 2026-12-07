# Retrieval-Augmented Generation (RAG) — краткое исследование

## Ключевые факты

1. **Определение.** Retrieval-augmented generation (RAG) — подход к генерации текста, который
   комбинирует **параметрическую** память языковой модели (её обученные веса) и
   **непараметрическую** память — явный индекс документов (например, векторный
   индекс над Википедией), доступ к которому осуществляется нейросетевым
   ретривером. Извлечённые отрывки (passages) подставляются в контекст модели,
   которая затем генерирует ответ.
   Источник: [arXiv:2005.11401 — Lewis et al., 2020](https://arxiv.org/abs/2005.11401).

2. **Оригинальная статья.** Концепцию RAG впервые предложили Patrick Lewis, Ethan Perez,
   Aleksandra Piktus и соавторы в статье
   **«Retrieval-Augmented Generation for Knowledge-Intensive NLP Tasks»**
   (arXiv:2005.11401, NeurIPS 2020). Модель RAG-Seq/RAG-Net строится как
   seq2seq-генератор + dense vector index над Википедией, опрашиваемый
   нейросетевым ретривером. Авторы установили state-of-the-art на трёх
   открытых QA-задачах и показали, что RAG-модели генерируют «более
   конкретный, разнообразный и фактический» текст, чем чисто параметрический
   seq2seq-базелин.
   Источник: [arXiv:2005.11401](https://arxiv.org/abs/2005.11401).

3. **Почему это нужно LLM.** Чистые LLM хранят факты в весах, но
   (а) их знания «загнаны» на момент обучения и тяжело обновляются без
   дообучения, (б) они склонны к **галлюцинациям** — генерации правдоподобных,
   но ложных утверждений. RAG позволяет привязать ответ к конкретной
   цитате из базы знаний (provenance), уменьшить долю выдумок и обновлять
   знания, просто меняя индекс, а не перетренировывая модель.
   Источники:
   [Retrieval-augmented generation — Wikipedia](https://en.wikipedia.org/wiki/Retrieval-augmented_generation),
   [Hallucination (artificial intelligence) — Wikipedia](https://en.wikipedia.org/wiki/Hallucination_(artificial_intelligence)),
   [Large language model — Wikipedia](https://en.wikipedia.org/wiki/Large_language_model).

4. **Практическая реализация.** Сегодня RAG — стандартный паттерн
   корпоративных LLM-приложений. Его активно реализуют фреймворки
   **LlamaIndex** («Turn documents into AI-ready context») и **LangChain**
   («The open agent platform to own your intelligence»), которые предоставляют
   готовые конвейеры: индексируют документы, строят векторные хранилища и
   подключают ретривер к LLM.
   Источники:
   [LlamaIndex](https://www.llamaindex.ai/),
   [LangChain](https://www.langchain.com/).

5. **Общий контекст.** RAG — один из основных способов сделать LLM
   пригодными для «knowledge-intensive» задач: вместо того, чтобы заставить
   модель запомить весь корпус, модель «думает на основе» документов,
   подобранных под запрос. Это даёт компромисс между гибкостью
   генеративных моделей и точностью классического информационного поиска.
   Источник: [Retrieval-augmented generation — Wikipedia](https://en.wikipedia.org/wiki/Retrieval-augmented_generation).

## Список источников (подробнее в `sources.json`)

- https://en.wikipedia.org/wiki/Retrieval-augmented_generation
- https://arxiv.org/abs/2005.11401
- https://www.llamaindex.ai/
- https://www.langchain.com/
- https://en.wikipedia.org/wiki/Large_language_model
- https://en.wikipedia.org/wiki/Hallucination_(artificial_intelligence)
