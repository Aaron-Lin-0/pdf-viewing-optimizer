"""Check the independent geometry bound on varied synthetic PDF operands."""

from fractions import Fraction
import unittest

from tools.vector_study_placement import RESEARCH_BOUND_PT, candidate_placement, verify_placement


class VectorStudyPlacementTests(unittest.TestCase):
    def test_exact_fit_with_rotated_child_and_off_origin_bounds(self):
        rect = (10,20,22,24)
        box = (1,2,5,8)
        matrix = (0,1,-1,0,5,7)
        self.assertEqual(verify_placement(rect,box,matrix,(2,0,0,1,16,12),limit_pt=0),0)
        self.assertEqual(candidate_placement(rect,box,matrix),('2','0','0','1','16','12'))

    def test_fractional_bounds_have_a_positive_small_verified_shift(self):
        rect = ('10.23456','-12.34567','47.12345','7.67890')
        box = ('-2.12345','3.12345','9.54321','14.65432')
        matrix = ('1.1','0.25','-0.33','1.05','-0.625','0.5')
        saved = candidate_placement(rect,box,matrix)
        bound = verify_placement(rect,box,matrix,saved)
        self.assertGreater(bound,0)
        self.assertLessEqual(bound,RESEARCH_BOUND_PT)
        with self.assertRaisesRegex(ValueError,'exceeds'):
            verify_placement(rect,box,matrix,saved,limit_pt=0)

    def test_independent_bound_rejects_tiny_drawing_shifts_at_large_page_units(self):
        geometry = ((0,0,10,10),(0,0,10,10),(1,0,0,1,0,0))
        saved = (1,0,0,1,'0.0001',0)
        self.assertEqual(verify_placement(*geometry,saved),Fraction(1,10000))
        with self.assertRaisesRegex(ValueError,'exceeds'):
            verify_placement(*geometry,saved,user_unit=2)
        with self.assertRaisesRegex(ValueError,'positive scale'):
            verify_placement(*geometry,(1,'0.000000001',0,1,0,0))

    def test_bounds_that_collapse_in_binary32_are_ineligible(self):
        with self.assertRaisesRegex(ValueError,'collapsed'):
            candidate_placement((0,0,10,10),(2**25,0,2**25+1,1),(1,0,0,1,0,0))

    def test_bad_shape_does_not_admit_a_degenerate_fit(self):
        with self.assertRaisesRegex(ValueError,'Degenerate'):
            verify_placement((0,0,10,10),(0,0,10,10),(1,1,1,1,0,0),(1,0,0,1,0,0))
