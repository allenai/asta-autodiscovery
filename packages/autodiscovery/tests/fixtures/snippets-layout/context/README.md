# kano

This folder is the dataset's documentation. Beside it, `../source/` holds the data as delivered. Both are read-only: write your outputs elsewhere.

- `metadata.json`: the dataset metadata: each data file, and the description of the dataset you were given, each sentence of which cites the snippets it rests on by id, such as [E12].
- `snippets.json`: passages of the source documents, each an item of `data` with its `id` (E12) and `topic`: an OCR block of the documents, word for word, except that any sentence reporting a result is replaced by [removed: result statement].
- `../source/`: the data as delivered, in the layout it came in (data files: `kano_project/data/kano.db`). Any code in it came with the data: using it is optional, and its constants and modelling choices are the choices of the project that wrote it, not facts about the data.

Refer to these files by paths relative to this folder (`../source/...`, `snippets.json`) or to the data library directories you were given, never by an absolute path of the working directory you run in, which changes from one run to the next.

Each E-ID is an item of `snippets.json` (its `data[].id`). When you rely on a snippet, cite it by its id in square brackets, such as [E12] or [E3, E25], in your plan, code comments and conclusions.
