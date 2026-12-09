"""Bengali for the monitor and Search Console replies.

Both modules used to build their owner-facing sentences in English inside
the code, so no behavioural lesson could ever fix them. Every sentence
they send now comes from here: Bengali script, tumi form, same data.

Literal on purpose: site hosts, numbers, units, and the product or
industry names he already reads in Bengali (Search Console, SSL, IST,
CTR, position). Everything else is Bengali.

Pure functions, standard library only.
"""


# -- durations and small words -------------------------------------------------

def duration(secs):
    secs = int(secs)
    if secs < 90:
        return "%d সেকেন্ড" % secs
    if secs < 5400:
        return "%d মিনিট" % (secs // 60)
    return "%.1f ঘণ্টা" % (secs / 3600.0)


def up_word():
    return "চালু"


def down_word():
    return "বন্ধ"


# -- one check -----------------------------------------------------------------

def no_response():
    return "কোনো সাড়া নেই"


def server_error(code):
    return "সার্ভারে error %d" % code


def homepage_404():
    return "হোমপেজ 404 দিচ্ছে"


def ok(code):
    return "ঠিক আছে (%d)" % code


def recovered():
    return "আবার চেক করে ঠিক পাওয়া গেছে"


# -- the watch list ------------------------------------------------------------

def not_a_site():
    return "এটা সাইটের ঠিকানা মনে হচ্ছে না।"


def now_watching(host):
    return "%s এখন নজরে রাখছি।" % host


def stopped_watching(host):
    return "%s আর নজরে রাখছি না।" % host


def was_not_watching(host):
    return "%s আমি নজরে রাখছিলাম না।" % host


# -- alerts --------------------------------------------------------------------

def alert_down(name, url, why, clock):
    return "%s (%s) বন্ধ: %s। প্রথম ব্যর্থ %s IST-এ।" % (name, url, why, clock)


def alert_still_down(name, url, why, for_):
    return "%s (%s) এখনও বন্ধ: %s, %s ধরে বন্ধ আছে।" % (name, url, why, for_)


def alert_back_up(name, url, after):
    return "%s (%s) আবার চালু হয়েছে, %s পরে।" % (name, url, after)


def alert_ssl(name, days):
    return "%s-এর SSL সার্টিফিকেটের মেয়াদ %d দিন পরে শেষ।" % (name, days)


# -- briefing ------------------------------------------------------------------

def briefing_title(day):
    return "সকালের রিপোর্ট, %s IST" % day


def site_no_checks(name):
    return "- %s: এখনও কোনো চেক হয়নি" % name


def site_down_since(for_):
    return "বন্ধ, %s ধরে" % for_


def site_line(name, status, secs, pct, bad, avg, extra):
    return ("- %s: %s, এখন %.2fs, 24 ঘণ্টার আপটাইম %.1f%% (%dটি চেক ব্যর্থ), "
            "গড় %.2fs%s" % (name, status, secs, pct, bad, avg, extra))


def ssl_left(days):
    return ", SSL %d দিন বাকি" % days


def visitors_unknown():
    return ("ভিজিটর: কোনো অ্যানালিটিক্স সোর্স যুক্ত নেই, তাই ভিজিটরের সংখ্যা "
            "আমার কাছে নেই।")


def all_healthy():
    return "সব সাইট ঠিক আছে।"


def need_attention(n):
    return "%dটি সাইটে নজর দেওয়া দরকার।" % n


# -- status --------------------------------------------------------------------

def watching(n):
    return "%dটি সাইট নজরে রাখছি:" % n


def status_not_checked(name):
    return "- %s: এখনও চেক করা হয়নি" % name


def status_line(name, is_up, secs, ago):
    return "- %s: %s (%.2fs, %s আগে চেক করা)" % (
        name, up_word() if is_up else down_word(), secs, ago)


# -- Search Console ------------------------------------------------------------

def sc_header():
    return "Search Console:"


def sc_not_connected():
    return ("Search Console: যুক্ত করা নেই (docs/search-console-setup.md "
            "দেখো)।")


def sc_could_not_read(reason):
    return "Search Console: পড়তে পারিনি (%s)।" % reason


def sc_no_data(name):
    return "- %s: গত 7 দিনে কোনো সার্চ ডেটা নেই" % name


def sc_no_properties():
    return "এই Google অ্যাকাউন্টে কোনো প্রপার্টি দেখা যাচ্ছে না।"


def sc_usage():
    return ("ব্যবহার: gsc sites | gsc queries|pages|opportunities <site>")


def sc_no_match(name):
    return "'%s' নামে কোনো প্রপার্টি মেলেনি। 'gsc sites' দিয়ে দেখো।" % name


def sc_no_property():
    return "Search Console: যুক্ত আছে, কিন্তু মিলে এমন প্রপার্টি নেই।"


def sc_line(name, clicks, imps, top):
    return ("- %s (গত 7 দিন, শুধু বেশি ক্লিক পাওয়া কীওয়ার্ড): %d ক্লিক, "
            "%d ইমপ্রেশন; শীর্ষ: %s" % (name, clicks, imps, top))


def rows_empty(title, site):
    return "%s: %s-এর কোনো ডেটা নেই।" % (title, site)


def rows_title(title, site):
    return "%s — %s (গত 28 দিন):" % (title, site)


def row_line(key, clicks, imps, pos, ctr):
    return ("- %s: %d ক্লিক, %d ইমপ্রেশন, position %.1f, CTR %.1f%%" % (
        key, clicks, imps, pos, ctr))


def top_title(dim):
    if dim == "page":
        return "যে পেজগুলো বেশি ক্লিক পেয়েছে"
    return "যে কীওয়ার্ডগুলো বেশি ক্লিক পেয়েছে"


def opportunity_title():
    return "প্রথম পেজের কাছাকাছি কীওয়ার্ড (position 4-20)"


# -- GitHub commits ------------------------------------------------------------

def repo_commits_title(repo, n):
    return "%s-এর শেষ %dটি commit:" % (repo, n)


def repo_commit_line(sha, msg, date):
    return "- %s — %s (%s)" % (sha, msg, date)


def repo_no_commits(repo):
    return "%s-এ কোনো commit পাইনি।" % repo


# -- server changes ------------------------------------------------------------

def restart_ask(svc):
    return ("%s restart করব? সার্ভারে সত্যিই %s restart হবে, তাই আগে "
            "জিজ্ঞেস করছি। হ্যাঁ বললে করব, না বললে কিছুই করব না।" % (svc, svc))


def restarted(svc):
    return "%s restart হয়ে গেছে।" % svc


def restart_failed(svc, reason):
    return "%s restart হয়নি: %s।" % (svc, reason)


def restart_cancelled(svc):
    return "ঠিক আছে, %s restart করিনি।" % svc


# -- progress and GitHub lists -------------------------------------------------

def progress(tools):
    return "কাজ শুরু করেছি (%s), একটু অপেক্ষা করো।" % tools


def repos_title():
    return "রিপো:"


def repo_line(name, private=False):
    return "- %s%s" % (name, " (প্রাইভেট)" if private else "")


def repo_issues_title(repo):
    return "%s-এ খোলা issue:" % repo


def repo_no_issues(repo):
    return "%s-এ কোনো খোলা issue নেই।" % repo


def repo_prs_title(repo):
    return "%s-এ খোলা PR:" % repo


def repo_no_prs(repo):
    return "%s-এ কোনো খোলা PR নেই।" % repo


def gsc_connected(sites):
    return "Search Console যুক্ত হয়েছে, %dটি সাইট পাওয়া গেছে।" % sites


def gsc_connected_no_sites():
    return ("Search Console যুক্ত হয়েছে, কিন্তু এই Google অ্যাকাউন্টে কোনো "
            "সাইট নেই।")


def gsc_saved_but_not_confirmed():
    return ("Search Console কাজ করছে, কিন্তু token সার্ভারে রাখা যায়নি (ফাইল "
            "লেখা যাচ্ছে না)। সেটআপ ঠিক করতে হবে, তাই connected বলছি না।")


def gsc_missing():
    return "Search Console যুক্ত করা নেই।"


def ask_in_bengali():
    return ("উত্তরটা বাংলায় গুছিয়ে বলতে পারলাম না। একবার আবার জিজ্ঞেস করো, "
            "আমি বাংলাতেই উত্তর দেব।")
