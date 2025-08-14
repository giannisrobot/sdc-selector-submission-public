import os
import random
import argparse
import grpc
import concurrent.futures as fut

import competition_pb2
import competition_pb2_grpc


class SampleTestSelector(competition_pb2_grpc.CompetitionToolServicer):
    """
    Sample test selector implementing the CompetitionTool interface.
    """

    def Name(self, request, context):
        return competition_pb2.NameReply(name="random_sample_test_selector")

    def Initialize(self, request_iterator, context):
        """Receives previous oracle results (fail/pass) and test cases."""
        for oracle in request_iterator:
            oracle: competition_pb2.Oracle = oracle
            print(f"hasFailed={oracle.hasFailed}\ttestId={oracle.testCase.testId}")
        return competition_pb2.InitializationReply(ok=True)

    def Select(self, request_iterator, context):
        """Bidirectional streaming: receives SDCTestCase, yields SelectionReply."""
        for sdc_test_case in request_iterator:
            sdc_test_case: competition_pb2.SDCTestCase = sdc_test_case
            print(f"testId={sdc_test_case.testId}")
            # Simple baseline: randomly select ~50% of incoming tests
            if random.randint(0, 1) < 1:
                yield competition_pb2.SelectionReply(testId=sdc_test_case.testId)


def resolve_port() -> str:
    """
    Precedence: CLI arg -p/--port  →  env GRPC_PORT  →  default '4545'
    Always returns a string.
    """
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("-p", "--port")
    args, _ = parser.parse_known_args()
    port = args.port or os.environ.get("GRCP_PORT") or os.environ.get("GRPC_PORT") or "4545"
    port = str(port).strip()
    return port if port else "4545"


def serve():
    grpc_port = resolve_port()
    grpc_url = f"[::]:{grpc_port}"

    print("IMAGE_BUILD_TAG: 2025-08-14-5")  # bump this string if you want to confirm rebuilds
    print(f"start test selector on {grpc_url}")

    server = grpc.server(fut.ThreadPoolExecutor(max_workers=2))
    competition_pb2_grpc.add_CompetitionToolServicer_to_server(SampleTestSelector(), server)

    server.add_insecure_port(grpc_url)
    print(f"start server on port {grpc_port}")
    server.start()
    print("server is running")
    server.wait_for_termination()
    print("server terminated")


if __name__ == "__main__":
    serve()
