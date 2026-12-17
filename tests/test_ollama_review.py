import contextlib
import io
import unittest
from unittest.mock import patch

from ci import ollama_pr_review as review


class OllamaReviewTests(unittest.TestCase):
    def test_refused_review_is_reported_without_retry(self):
        response = {"message": {"content": "I cannot assist with this request."}}
        with patch.object(review, "request_json", return_value=response) as request:
            with self.assertRaisesRegex(RuntimeError, "Ollama refused"):
                review.ask_ollama("http://ollama.test", "test-model", "owner/studio", "19", "diff")
        request.assert_called_once()
        self.assertEqual(request.call_args.kwargs["timeout"], 600)

    def test_request_timeout_identifies_the_endpoint(self):
        with patch.object(review.urllib.request, "urlopen", side_effect=TimeoutError()):
            with self.assertRaisesRegex(RuntimeError, "timed out after 600 seconds for http://ollama.test/api/chat"):
                review.request_json("POST", "http://ollama.test/api/chat", timeout=600)

    def test_posts_review_for_pull_request_with_bounded_diff(self):
        env = {
            "DRONE_PULL_REQUEST": "19",
            "DRONE_REPO_NAMESPACE": "owner",
            "DRONE_REPO_NAME": "studio",
            "GITEA_SERVER": "https://gitea.test",
            "GITEA_TOKEN": "test-token",
            "OLLAMA_URL": "http://ollama.test",
            "OLLAMA_MODEL": "test-model",
        }
        with patch.dict("os.environ", env, clear=True), \
             patch.object(review, "get_pr_files", return_value=[{"status": "modified"}]), \
             patch.object(review, "get_pr_diff", return_value="x" * 25000), \
             patch.object(review, "ask_ollama", return_value="No findings.") as ask, \
             patch.object(review, "post_issue_comment") as post, \
             contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(review.main(), 0)
        self.assertEqual(ask.call_args.args[4], "x" * 24000 + "\n[truncated]\n")
        self.assertIn("No findings.", post.call_args.args[-1])

    def test_review_failure_is_reported(self):
        env = {
            "DRONE_PULL_REQUEST": "19",
            "DRONE_REPO_NAMESPACE": "owner",
            "DRONE_REPO_NAME": "studio",
            "GITEA_SERVER": "https://gitea.test",
            "GITEA_TOKEN": "test-token",
            "OLLAMA_URL": "http://ollama.test",
            "OLLAMA_MODEL": "test-model",
        }
        stderr = io.StringIO()
        with patch.dict("os.environ", env, clear=True), \
             patch.object(review, "get_pr_files", side_effect=RuntimeError("Gitea unavailable")), \
             patch.object(review, "post_issue_comment") as post, \
             contextlib.redirect_stderr(stderr):
            self.assertEqual(review.main(), 1)
        self.assertIn("Gitea unavailable", stderr.getvalue())
        post.assert_not_called()


if __name__ == "__main__":
    unittest.main()
