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
            assert decorations.put({'text': 'x', 'emoji': 'e' * 99})[1] == 400
        finally:
            del os.environ['APKOS_DECORATIONS_FILE']


if __name__ == '__main__':
    test_set_read_remove()
    print('ok')
