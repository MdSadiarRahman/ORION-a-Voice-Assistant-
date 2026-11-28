import json, sys, os

# Ensure project root is on sys.path
project_root = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
if project_root not in sys.path:
    sys.path.append(project_root)


def main():
    from src.assignment_agent.assignment_controller import AssignmentController
    result = AssignmentController.execute_assignment_workflow('sample_assignment.md')
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
