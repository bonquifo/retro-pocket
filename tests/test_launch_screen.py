"""The launch screen: its logo, its timing, and how the library takes over from it."""
import os
import unittest

os.environ['SDL_VIDEODRIVER'] = 'dummy'
os.environ['SDL_AUDIODRIVER'] = 'dummy'
try:
    import pygame as pg
except ImportError:
    pg = None

if pg is not None:
    import launch_screen
    from launch_screen import LaunchScreen

GAME = {'id': 'red', 'title': 'Pokémon Red', 'platform': 'GB', 'year': 1998}


@unittest.skipIf(pg is None, 'pygame-ce not installed')
class LogoTest(unittest.TestCase):
    def test_pixel_maps(self):
        for rows in (launch_screen.DEVICE, launch_screen.POCKET):
            self.assertEqual(len({len(row) for row in rows}), 1)
            self.assertLessEqual(set(''.join(rows)), set(launch_screen.PALETTE) | {'.'})
        self.assertEqual(launch_screen.logo(3).get_size(), (launch_screen.LOGO_W * 3, launch_screen.LOGO_H * 3))

    def test_device_rises_and_its_screen_lights_up(self):
        top = (launch_screen.DEVICE_X + 1, 0)  # The device's top edge when fully out
        self.assertEqual(launch_screen.logo(1, 0).get_at(top).a, 255)
        self.assertEqual(launch_screen.logo(1, 3).get_at(top).a, 0)
        # Nothing of the device shows below the pocket, however deep it is.
        bottom = launch_screen.logo(1, 0).subsurface((0, launch_screen.POCKET_Y, launch_screen.LOGO_W,
                                                      len(launch_screen.POCKET)))
        deep = launch_screen.logo(1, launch_screen.RISE_ROWS).subsurface(bottom.get_rect().move(0, launch_screen.POCKET_Y))
        self.assertEqual(pg.image.tobytes(bottom, 'RGBA'), pg.image.tobytes(deep, 'RGBA'))
        screen = (launch_screen.DEVICE_X + 4, 3)
        self.assertEqual(launch_screen.logo(1, 0, screen_on=True).get_at(screen), pg.Color(launch_screen.PALETTE['s']))
        self.assertEqual(launch_screen.logo(1, 0, screen_on=False).get_at(screen),
                         pg.Color(launch_screen.SCREEN_OFF['s']))

    def test_window_icon(self):
        icon = launch_screen.window_icon(64)
        self.assertEqual(icon.get_size(), (64, 64))
        self.assertEqual(icon.get_at((0, 0)).a, 0)
        self.assertEqual(icon.get_at((32, 32)).a, 255)


@unittest.skipIf(pg is None, 'pygame-ce not installed')
class TimingTest(unittest.TestCase):
    def setUp(self):
        pg.font.init()
        self.addCleanup(pg.font.quit)
        self.now = 0.0
        self.screen = LaunchScreen((840, 620), '1.2.0', clock=lambda: self.now)

    def at(self, elapsed, busy=False):
        self.now = elapsed
        self.screen.step(busy)

    def test_shown_for_a_moment(self):
        self.at(launch_screen.SHORTEST - 0.1)
        self.assertIsNone(self.screen.leaving)
        self.assertEqual(self.screen.opacity(), 255)
        self.at(launch_screen.SHORTEST)
        self.at(launch_screen.SHORTEST + launch_screen.FADE / 2)
        self.assertTrue(0 < self.screen.opacity() < 255)
        self.assertFalse(self.screen.done)
        self.at(launch_screen.SHORTEST + launch_screen.FADE)
        self.assertEqual(self.screen.opacity(), 0)
        self.assertTrue(self.screen.done)

    def test_longer_while_games_load_but_not_too_long(self):
        self.at(launch_screen.SHORTEST + 1, busy=True)
        self.assertIsNone(self.screen.leaving)
        self.at(launch_screen.LONGEST, busy=True)
        self.assertIsNotNone(self.screen.leaving)

    def test_skip(self):
        self.at(0.1)
        self.screen.skip()
        self.at(0.1 + launch_screen.FADE)
        self.assertTrue(self.screen.done)

    def test_frames(self):
        fonts = {n: pg.font.Font(None, n) for n in (20, 40)}
        self.at(0)
        first = self.screen.render(fonts, 'Loading your games… 1/3').copy()
        self.at(launch_screen.RISE + 0.5)
        later = self.screen.render(fonts)
        self.assertEqual(later.get_size(), (840, 620))
        self.assertNotEqual(pg.image.tobytes(first, 'RGB'), pg.image.tobytes(later, 'RGB'))
        self.assertEqual(later.get_at((5, 5)), pg.Color(launch_screen.BG))


@unittest.skipIf(pg is None, 'pygame-ce not installed')
class AppLaunchTest(unittest.TestCase):
    def setUp(self):
        import gc
        gc.collect()  # As in test_app: windows from earlier tests go first.

    def app(self, **options):
        from app import App
        app = App(type('Catalogue', (), {'games': [GAME]})(), **options)
        self.addCleanup(pg.quit)
        return app

    def test_off_unless_asked(self):
        self.assertIsNone(self.app().launch)

    def test_a_key_skips_to_the_library_and_goes_no_further(self):
        app = self.app(launch_screen=True)
        self.assertIsNotNone(app.launch)
        self.assertFalse(app.show_all)
        pg.event.post(pg.event.Event(pg.KEYDOWN, key=pg.K_c, mod=0, unicode='c', scancode=0))
        app.run_launch_screen(pg.time.Clock())
        self.assertIsNone(app.launch)
        self.assertTrue(app.running)
        self.assertFalse(app.show_all)  # C would have switched to the full catalogue
        app.draw()  # The library draws as before
        self.assertIn('view:all', app.actions)

    def test_closing_the_window_during_it(self):
        app = self.app(launch_screen=True)
        pg.event.post(pg.event.Event(pg.QUIT))
        app.run_launch_screen(pg.time.Clock())
        self.assertFalse(app.running)


if __name__ == '__main__':
    unittest.main()
