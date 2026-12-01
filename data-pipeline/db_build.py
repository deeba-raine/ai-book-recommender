import re
import ast
import json
import pandas as pd
from datetime import date
import database_manager as db
from collections import defaultdict

# tags list for appending to books
TAGS = ast.literal_eval(open('tags.txt', encoding='utf-8').read())
GROUPS = {
    'science-fiction': ['sci-fi', 'scifi', 'sf', 'sciencefiction'],
    'sci-fi-fantasy': ['sf-fantasy', 'sff', 'sf-f', 'fantasy-sf', 'fantasy-sci-fi', 'fantasy-scifi', 'scifi-fantasy', 'sci-fi-fantasy', 'science-fiction-fantasy', 'sci-fi-and-fantasy', 'science-fiction-and-fantasy', 'fantasy-science-fiction'],
    'fantasy': ['fantasy-fiction', 'genre-fantasy', 'fantasia'],
    'paranormal-fantasy': ['fantasy-paranormal'],
    'paranormal-romance': ['romance-paranormal', 'pnr'],
    'young-adult': ['ya', 'youngadult', 'ya-books', 'ya-lit', 'ya-fiction', 'young-adult-fiction'],
    'young-adult-fantasy': ['ya-fantasy'],
    'non-fiction': ['nonfiction', 'nonfic', 'non-fic', 'nf'],
    'biography': ['bio', 'biographies', 'biographical'],
    'autobiography': ['auto-biography', 'autobiographies'],
    'biography-memoir': ['memoir-biography', 'biographies-memoirs', 'memoirs-biographies', 'biography-and-memoir', 'biographies-and-memoirs', 'memoir-bio', 'bio-memoir', 'memoir-autobiography', 'autobiography-memoir', 'biography-autobiography'],
    'children': ['childrens', 'kids', 'kid-lit', 'kids-books', 'children-books', 'childrens-books', 'children-s-lit', 'childrens-lit', 'childrens-literature', 'children-s-fiction', 'childrens-fiction', 'for-the-kids', 'juvenile', 'juvenile-fiction'],
    'picture-book': ['picturebooks', 'picture', 'childrens-picture-books', 'children-s-picture-books'],
    'mystery-thriller': ['mystery-thrillers', 'mystery-suspense', 'mystery-thriller-suspense', 'mystery-suspense-thriller', 'mysteries-thrillers', 'thriller-mystery'],
    'crime-mystery': ['crime-and-mystery', 'mystery-crime', 'crime-mystery-thriller', 'mystery-detective', 'crime-detective'],
    'thriller': ['thrillers', 'thriller-suspense', 'suspense-thriller'],
    'cozy-mystery': ['cozy-mysteries', 'cozies', 'mystery-cozy'],
    'historical-fiction': ['historicalfiction', 'historic-fiction', 'fiction-historical', 'historical-novels', 'genre-historical'],
    'romance': ['romances', 'romance-novels', 'genre-romance'],
    'contemporary-romance': ['romance-contemporary'],
    'romantic-suspense': ['romance-suspense'],
    'm-m': ['mm', 'mlm'],
    'm-m-romance': ['mm-romance', 'mlm-romance'],
    'm-m-contemporary': ['mm-contemporary'],
    'lesbian': ['lesbians', 'wlw', 'sapphic', 'f-f'],
    'lgbtq': ['lgbt', 'lgbtqia', 'glbt', 'queer'],
    'dystopian': ['dystopia'],
    'post-apocalyptic': ['post-apocalypse', 'apocalyptic', 'apocalypse', 'dystopian-post-apocalyptic'],
    'graphic-novels': ['graphic-novel', 'graphicnovels', 'graphic', 'comics-graphic-novels', 'graphic-novels-comics', 'comics-and-graphic-novels', 'graphic-novels-and-comics', 'sequential-art'],
    'comics': ['comic', 'comic-book', 'comic-books', 'comix'],
    'manga': ['mangas', 'manga-read', 'read-manga', 'manga-manhwa'],
    'humor': ['humour', 'humorous', 'funny', 'comedy'],
    'classics': ['classic', 'classic-fiction', 'classic-lit', 'classic-literature', 'the-classics', 'classici', 'clásicos', 'classics-to-read'],
    'literary-fiction': ['literary'],
    'self-help': ['self-improvement', 'self-development', 'personal-development', 'personal-growth'],
    'spirituality': ['spiritual', 'religion-spirituality'],
    'religion': ['religious'],
    'christian': ['christianity', 'christian-books', 'christian-living'],
    'american-history': ['us-history'],
    'world-war-ii': ['world-war-2', 'wwii', 'ww2'],
    'erotica': ['erotic', 'smut'],
    'alpha-male': ['alpha', 'alpha-males'],
    'first-in-series': ['1st-in-series', 'first-in-a-series'],
    'female-authors': ['female-author', 'women-authors', 'women-writers'],
    'poetry': ['poems'],
    'short-stories': ['short-story', 'short-story-collection', 'short-story-collections', 'short-fiction', 'stories'],
    'cookbooks': ['cookbook', 'cooking'],
    'psychology': ['psych'],
    'mental-health': ['mental-illness'],
    'vampires': ['vampire', 'vamps'],
    'magical-realism': ['magic-realism'],
    'speculative-fiction': ['speculative'],
    'contemporary': ['contemporary-fiction', 'genre-contemporary'],
    'french': ['francais', 'français', 'french-literature', 'french-lit'],
    'german': ['deutsch', 'german-literature'],
    'british': ['british-literature', 'british-lit', 'brit-lit'],
    'american': ['american-literature', 'american-lit', 'american-fiction', 'americana'],
    'cyberpunk': [], 'hard-science-fiction': ['hard-sci-fi'], 'military-science-fiction': ['military-sci-fi'],
    'legal-thriller': ['legal-thrillers'], 'medical-thriller': ['medical-thrillers'],
    'rom-com': ['romcom', 'rom-coms', 'romcoms'], 'litrpg': [], 'light-novel': ['light-novels'],
    'pirates': [], 'mathematics': ['math', 'maths'], 'physics': [], 'astronomy': [],
    'computer-science': ['programming', 'coding'], 'finance': ['investing', 'personal-finance'],
    'marketing': [], 'management': [], 'productivity': [], 'mindfulness': ['meditation'],
    'buddhism': ['buddhist'], 'occult': [], 'photography': [], 'gardening': [], 'crafts': ['craft'],
    'fashion': [], 'film': ['movies'], 'architecture': [], 'diaries': ['diary', 'journals'],
    'letters': [], 'artificial-intelligence': ['ai'], 'robots': ['robot'],
}

# tag processing
def tagKey(t):
    k = re.sub(r'[\W_]+', '', t.lower())
    return k[:-1] if len(k) > 3 and k.endswith('s') and not k.endswith('ss') else k

def pick(ms):
    ok = [m for m in ms if not re.search(r'-s(-|$)', m)] or ms
    return min(ok, key=lambda m: ('-' not in m, len(m), m))

TAGS |= {v for name, vs in GROUPS.items() for v in vs + [name]}
KEYMAP = {tagKey(v): name for name, vs in GROUPS.items() for v in vs + [name]}
auto = defaultdict(list)
for t in TAGS:
    if tagKey(t) not in KEYMAP: auto[tagKey(t)].append(t)
KEYMAP |= {k: pick(ms) for k, ms in auto.items()}
LOOKUP = {t: KEYMAP[tagKey(t)] for t in TAGS}

def collapse(shelves):
    return ",".join(dict.fromkeys(LOOKUP[s['name']] for s in asList(shelves) if s['name'] in LOOKUP))

def asList(n) -> list:
    # json list to python list
    if isinstance(n, str):
        try:
            n = ast.literal_eval(n)
        except (ValueError, SyntaxError):
            return []
    return n if isinstance(n, list) else []

# replace author ids with the author names
def pair(books: pd.DataFrame, names: dict, arg1: str, arg2: str=None) -> None:
    if arg2:
        books[arg1] = books[arg1].map(lambda a: ", ".join([names[x[arg2]] for x in asList(a) if x[arg2] in names]))
        return
    books[arg1] = books[arg1].map(lambda a: ", ".join(names[i] for i in asList(a) if i in names))

# libarary processing excluding tags
def process(books: pd.DataFrame) -> pd.DataFrame:
    out = pd.DataFrame()
    out = books.drop(columns=['isbn', 'text_reviews_count', 'asin', 'kindle_asin', 'format', 'link', 'isbn13', 'edition_information', 'url', 'ratings_count', 'work_id', 'title_without_series'])

    # map is_ebook
    out['is_ebook'] = out['is_ebook'].str.lower()
    out['is_ebook'] = out['is_ebook'].map({'true': 1, 'false': 0})

    # process publication date
    out['pubDate'] = (out['publication_year'].astype(str) + '-' + out['publication_month'].astype(str).str.zfill(2) + '-' + out['publication_day'].astype(str).str.zfill(2))
    out = out.drop(columns=['publication_year', 'publication_month', 'publication_day'])

    # number conversions
    out['num_pages'] = pd.to_numeric(out['num_pages'], errors='coerce')
    out = out[out['num_pages'] > 0]
    out['book_id'] = out['book_id'].astype(int)

    out['average_rating'] = pd.to_numeric(out['average_rating'], errors='coerce')
    out['average_rating'] = out['average_rating'].fillna(0)

    # turn similar books list into string with comma seperators
    out['similar_books'] = out['similar_books'].map(", ".join)

    ### REPLACE WITH TAG PROCESSOR LATER
    out['tags'] = out['popular_shelves'].map(collapse)

    return out

# only run if database doesn't exist
if not db.DatabaseManager.present():
    # load authors as id name pairs
    with open('goodreads_book_authors.json', 'r', encoding='utf-8') as au:
        authors = dict()
        for line in au:
            if (x := json.loads(line)):
                authors[x['author_id']] = x['name']

    # load series as id name pairs
    with open('goodreads_book_series.json', 'r', encoding='utf-8') as se:
        series = dict()
        for line in se:
            if (x := json.loads(line)):
                series[x['series_id']] = x['title']

    # create database before loading books into it
    manager = db.DatabaseManager.get_instance(r"..\backend\books.db")

    # target info columns
    failed = 0
    with pd.read_json('goodreads_books.json', lines=True, chunksize=10000) as chunks:
        for chunk in chunks:
            # transform ids to names/titles
            pair(chunk, authors, 'authors', 'author_id')
            pair(chunk, series, 'series')

            # process chunk
            rows = process(chunk)

            # Extract features -- empty notes until user writes into them
            rows['notes'] = ''
            rows = rows[['book_id', 'title', 'authors', 'country_code', 'language_code', 'description', 'is_ebook', 'image_url', 'publisher', 'pubDate', 'series', 'tags', 'similar_books', 'num_pages', 'average_rating', 'notes']]

            # create nulls and attempt to push
            rows = rows.astype(object).where(rows.notna(), None)
            tag_rows = []
            for book_id, tags, book in zip(
                rows['book_id'], rows['tags'], rows.itertuples(index=False, name=None)
            ):
                if manager.addBook(book):
                    tag_rows.extend(
                        (int(book_id), tag) for tag in db.normalize_tags(tags)
                    )
                else:
                    failed += 1
            manager.conn.executemany(
                "INSERT OR IGNORE INTO book_tags (book_id, tag) VALUES (?, ?)",
                tag_rows,
            )
            manager.pushChanges()
            #break

    manager.conn.execute("INSERT INTO books_fts(books_fts) VALUES('rebuild')") 
    manager.conn.commit()
    print(f"Successful Build with {failed} Dropped Rows")