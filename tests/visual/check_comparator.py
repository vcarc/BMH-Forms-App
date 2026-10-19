"""Calibrate the screenshot comparator in the packaged browser, without services."""
import unittest
from playwright.sync_api import sync_playwright
from tests.visual.tailwind_regression import DIFF_IMAGES


class TestScreenshotComparator(unittest.TestCase):
    def test_reports_rounding_but_rejects_visible_or_widespread_changes(self):
        with sync_playwright() as p:
            browser = p.chromium.launch(args=['--no-sandbox'])
            try:
                page = browser.new_page()

                def png(width=20, color=240, count=0):
                    return page.evaluate("""({width,color,count}) => {
                        const c=document.createElement('canvas'); c.width=width; c.height=20;
                        const x=c.getContext('2d'); x.fillStyle='rgb(240,240,240)';
                        x.fillRect(0,0,width,20); x.fillStyle=`rgb(${color},${color},${color})`;
                        for(let n=0;n<count;n++) x.fillRect(n%width,Math.floor(n/width),1,1);
                        return c.toDataURL('image/png').split(',')[1];
                    }""", dict(width=width, color=color, count=count))

                before = png()
                same = page.evaluate(DIFF_IMAGES, dict(before=before, after=before))
                self.assertEqual(same['changed'], 0)
                rounding = page.evaluate(DIFF_IMAGES, dict(before=before, after=png(color=241, count=1)))
                self.assertEqual(rounding['rawChanged'], 1)
                self.assertEqual(rounding['changed'], 1)
                self.assertTrue(rounding['roundingOnly'])
                for color, count in ((242, 1), (241, 40), (50, 1)):
                    with self.subTest(color=color, count=count):
                        changed = page.evaluate(DIFF_IMAGES, dict(before=before, after=png(color=color, count=count)))
                        self.assertGreater(changed['changed'], 0)
                        self.assertFalse(changed['roundingOnly'])
                resized = page.evaluate(DIFF_IMAGES, dict(before=before, after=png(width=21)))
                self.assertFalse(resized['sameSize'])
            finally:
                browser.close()
