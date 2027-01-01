import unittest
from drift_beyond.domain.media_selection import is_lunar_documentary_asset, is_earth_moon_query


class LunarMediaSelectionTests(unittest.TestCase):
    def test_lunar_policy_does_not_apply_to_other_planets_moons(self):
        self.assertTrue(is_earth_moon_query('Apollo Saturn V booster'))
        self.assertTrue(is_earth_moon_query('Moon tidal deformation'))
        self.assertFalse(is_earth_moon_query('Europa ice moon'))
        self.assertFalse(is_earth_moon_query('Saturn moon Titan'))
        self.assertFalse(is_earth_moon_query('Miranda moon Verona Rupes'))
        self.assertFalse(is_earth_moon_query('Ariel moon surface grabens'))

    def test_keyword_matched_public_events_are_rejected(self):
        self.assertFalse(is_lunar_documentary_asset({'title': 'Apollo Moon Parade', 'description': 'Celebrating lunar surface exploration'}))

    def test_actual_lunar_science_is_accepted(self):
        self.assertTrue(is_lunar_documentary_asset({'title': 'Lunar fault scarps', 'description': 'LRO observations reveal fractures in the lunar crust.'}))

    def test_original_apollo_mission_photos_are_accepted(self):
        self.assertTrue(is_lunar_documentary_asset({'nasa_id': 'AS11-40-5952', 'title': 'Aldrin'}))

    def test_other_planets_and_generic_space_photos_are_rejected(self):
        self.assertFalse(is_lunar_documentary_asset({'title': 'Moon Europa', 'description': 'Crater surface of Jupiter satellite'}))
        self.assertFalse(is_lunar_documentary_asset({'title': 'Spacecraft photo', 'description': 'Earth clouds photographed from orbit'}))
