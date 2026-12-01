import unittest

from themeflow.theme.storyline import StorylineClusterer


class StorylineTests(unittest.TestCase):
    def test_groups_price_synonyms_into_one_storyline(self):
        events = [
            {"event_id": "a", "affected_concepts": ["MLCC概念"], "affected_industries": ["元器件"], "keywords": ["MLCC", "涨价"], "direction_hint": "bullish"},
            {"event_id": "b", "affected_concepts": ["MLCC概念"], "affected_industries": ["元器件"], "keywords": ["MLCC", "提价"], "direction_hint": "bullish"},
        ]
        storylines = StorylineClusterer().cluster(events)
        self.assertEqual(len(storylines), 1)
        self.assertEqual(storylines[0].event_ids, ["a", "b"])
        self.assertIn("price_up", storylines[0].storyline_key)

    def test_separates_opposite_direction_storylines(self):
        events = [
            {"event_id": "a", "affected_concepts": ["锂电池"], "keywords": ["涨价"], "direction_hint": "bullish"},
            {"event_id": "b", "affected_concepts": ["锂电池"], "keywords": ["降价"], "direction_hint": "bearish"},
        ]
        storylines = StorylineClusterer().cluster(events)
        self.assertEqual(len(storylines), 2)

    def test_no_sector_events_use_keyword_anchors_instead_of_one_neutral_bucket(self):
        events = [
            {"event_id": "a", "keywords": ["sandisk", "nasdaq100", "rebalance"], "direction_hint": "neutral"},
            {"event_id": "b", "keywords": ["washington", "budget", "deficit"], "direction_hint": "neutral"},
        ]
        storylines = StorylineClusterer().cluster(events)
        self.assertEqual(len(storylines), 2)


if __name__ == "__main__":
    unittest.main()
