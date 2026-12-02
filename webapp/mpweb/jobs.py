"""Scheduled jobs (run via the Toolforge jobs framework).

    python -m mpweb.jobs update-rc            # copy the mentees' recent changes
    python -m mpweb.jobs refresh-comentors    # co-mentors and pause flags from WP:MP
    python -m mpweb.jobs sync-mentees [--dry-run] [--force]   # mentorings from Kategorie:Benutzer:Mentee
"""
import argparse
import datetime as dt
import logging
import os
import sys

from .comentors import comentor_pairs, fetch_main_page, parse_mentor_templates
from .config import load_config
from .db import connect_from_config
from .helpers import utcnow
from .repository import MPRepository
from .sync import SyncAborted, sync_mentees
from .wiki import WikiRepository, mw_timestamp

log = logging.getLogger("mpweb.jobs")

ANALYTICS_HOST = "dewiki.analytics.db.svc.wikimedia.cloud"
RC_KEEP_DAYS = 30
# Changes can show up on the replica later than newer ones (replication lag): fetch this much
# before the newest copied change again; INSERT IGNORE on rc_id skips the ones already there.
RC_OVERLAP = dt.timedelta(hours=2)
# more recent changes than this that are gone at once: do not trust the replica
GONE_MIN, GONE_MAX_SHARE = 50, 0.25
META_COMENTORS_REVID = "comentors_revid"
META_COMENTORS_TEMPLATES = "comentors_templates"
# fewer mentor templates than this share of the last run: WP:MP was probably emptied or vandalised
MIN_TEMPLATE_SHARE = 0.5


class ComentorsAborted(RuntimeError):
    """WP:MP looks implausible; nothing was changed."""


def _repos(config):
    return (MPRepository(connect_from_config(config, "mp")),
            WikiRepository(connect_from_config(config, "wiki")))


def update_recent_changes(mp, wiki, now=None):
    """Copy new recent changes of mentees into ``mentees_recentchanges``."""
    now = now or utcnow()
    oldest = mw_timestamp(now - dt.timedelta(days=RC_KEEP_DAYS))
    latest = mp.latest_rc_timestamp()
    if latest:
        latest = mw_timestamp(dt.datetime.strptime(latest, "%Y%m%d%H%M%S") - RC_OVERLAP)
    since = max(latest or oldest, oldest)
    rows = wiki.mentee_recent_changes(since)
    inserted = mp.insert_recent_changes(rows)
    deleted = mp.delete_recent_changes_before(oldest)
    hidden = remove_hidden_recent_changes(mp, wiki)
    log.info("recent changes: %d fetched, %d new, %d expired, %d hidden or deleted on the wiki",
             len(rows), inserted, deleted, hidden)
    return inserted, deleted


def remove_hidden_recent_changes(mp, wiki):
    """Remove the copies of changes that were hidden or whose page was deleted on the wiki."""
    ids = set(mp.recent_change_ids())
    gone = ids - wiki.visible_recent_changes(ids) if ids else set()
    # so many at once is most likely a problem of the replica
    if len(gone) > max(GONE_MIN, len(ids) * GONE_MAX_SHARE):
        log.warning("recent changes: %d of %d are gone on the replica, nothing removed", len(gone), len(ids))
        return 0
    return mp.delete_recent_changes(gone)


def refresh_comentors(mp, fetch=fetch_main_page, force=False):
    """Update ``comentors`` and ``mentor.mentor_pause`` if WP:MP changed.

    Refuses (``ComentorsAborted``, nothing changed, exit 1) a page without mentor templates or
    with fewer than half of the last run's, unless *force*: an emptied or vandalised WP:MP would
    otherwise delete all co-mentors and pauses.
    """
    revid, text = fetch()
    if not force and mp.get_meta(META_COMENTORS_REVID) == str(revid):
        log.info("co-mentors: revision %s already processed", revid)
        return False
    parsed = parse_mentor_templates(text)
    last = mp.get_meta(META_COMENTORS_TEMPLATES)
    last = int(last) if last and last.isdecimal() else 0
    if not force and (not parsed or len(parsed) < last * MIN_TEMPLATE_SHARE):
        raise ComentorsAborted(f"revision {revid} has {len(parsed)} mentor templates, the last one {last}; "
                               "nothing changed (vandalism? check WP:MP or run with --force)")
    ids = mp.mentor_ids_by_name()
    pairs = comentor_pairs(parsed, ids)
    paused = {ids[name] for name, meta in parsed.items() if meta["pause"] and name in ids}
    mp.replace_comentors(pairs)
    mp.set_paused_mentors(paused)
    mp.set_meta(META_COMENTORS_REVID, revid)
    mp.set_meta(META_COMENTORS_TEMPLATES, len(parsed))
    log.info("co-mentors: revision %s, %d templates, %d pairs, %d paused",
             revid, len(parsed), len(pairs), len(paused))
    return True


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", choices=["update-rc", "refresh-comentors", "sync-mentees"])
    parser.add_argument("--force", action="store_true",
                        help="refresh even if unchanged or implausible / stop more mentorings than the safety limit")
    parser.add_argument("--dry-run", action="store_true", help="sync-mentees: only report, change nothing")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

    env = dict(os.environ)
    env.setdefault("WIKI_DB_HOST", ANALYTICS_HOST)  # jobs belong on the analytics replicas
    mp, wiki = _repos(load_config(env))
    try:
        if args.command == "update-rc":
            update_recent_changes(mp, wiki)
        elif args.command == "sync-mentees":
            sync_mentees(mp, wiki, dry_run=args.dry_run, force=args.force)
        else:
            refresh_comentors(mp, force=args.force)
    except SyncAborted as exc:
        log.error("sync-mentees aborted: %s", exc)
        return 1
    except ComentorsAborted as exc:
        log.error("refresh-comentors aborted: %s", exc)
        return 1
    finally:
        mp.close()
        wiki.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
