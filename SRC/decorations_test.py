# Part of the APK.audio project — http://APK.audio — made by Anthony Kuzub
# MIT Licence. Free, for everyone, for ever. Full text in LICENSE at the root.
"""osapi.decorations: one emoji + note per normalised text; empty removes it."""

import os
import tempfile

from osapi import decorations


def test_set_read_remove():
    with tempfile.TemporaryDirectory() as d:
        os.environ['APKOS_DECORATIONS_FILE'] = os.path.join(d, 'decorations.json')
        try:
            body, status = decorations.put({'text': '  3Dconnexion   SpaceNavigator ', 'emoji': '🕹️', 'note': 'CAD desk'})
            assert status == 200 and body['text'] == '3Dconnexion SpaceNavigator'
            items = decorations.all_items()['items']
            assert items['3Dconnexion SpaceNavigator']['emoji'] == '🕹️'
            assert decorations.put({'text': '3Dconnexion SpaceNavigator'})[1] == 200
            assert decorations.all_items()['items'] == {}
            assert decorations.put({'emoji': '🕹️'})[1] == 400
            # words in the emoji box are kept as the note (owner 2026-11-11), not refused
            assert decorations.put({'text': 'x', 'emoji': 'e' * 99})[0]['decoration']['note'] == 'e' * 99
        finally:
            del os.environ['APKOS_DECORATIONS_FILE']


def test_every_save_is_logged_and_words_in_the_emoji_box_are_a_note():
    with tempfile.TemporaryDirectory() as d:
        os.environ['APKOS_DECORATIONS_FILE'] = os.path.join(d, 'decorations.json')
        try:
            body, status = decorations.put({'text': 'SpaceNavigator', 'emoji': 'why can I not see this one'})
            assert status == 200, body
            assert body['decoration']['emoji'] == '' and body['decoration']['note'] == 'why can I not see this one'
            decorations.put({'text': 'SpaceNavigator', 'emoji': '🕹️', 'note': 'CAD desk'})
            decorations.put({'text': 'SpaceNavigator'})
            rows = decorations.log_rows()
            assert [r['action'] for r in rows] == ['set', 'set', 'removed'], rows
            assert rows[1]['emoji'] == '🕹️' and rows[1]['note'] == 'CAD desk'
            assert decorations.log_csv().splitlines()[0] == ','.join(decorations.LOG_FIELDS)
        finally:
            del os.environ['APKOS_DECORATIONS_FILE']


if __name__ == '__main__':
    test_set_read_remove()
    test_every_save_is_logged_and_words_in_the_emoji_box_are_a_note()
    print('ok')
