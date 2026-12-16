import argparse
import json

from issue_common import maintainers


def versions(component):
    """`3.5.1 × OL 1.56.0`; consumers and the spec scenarios may have neither."""
    parts = [v for v in (component.get('component_version'),
                         f"OL {component['openlineage_version']}" if component.get('openlineage_version') else None) if v]
    return ' × '.join(parts)


def get_failures(components, skip_maintainers=False, root='.'):
    result = ''
    for component in components:
        label = versions(component)
        result += f"## Component: {component['name']}{f' ({label})' if label else ''}\n"
        if not skip_maintainers:
            component_maintainers, _ = maintainers(component['component_type'], component['name'], root=root)
            result += "Maintainers for component: " + ' '.join(f"@{m}" for m in component_maintainers) + '  \n'
        for failed in component['scenarios']:
            result += f"### Scenario: {failed['name']}\n"
            if not skip_maintainers:
                _, scenario_maintainers = maintainers(component['component_type'], component['name'], failed['name'],
                                                      root=root)
                result += "Maintainers for scenario: " + ' '.join(f"@{m}" for m in scenario_maintainers) + '  \n'
            result += '\n'.join(
                [f"name: {t['name']},  \nvalidation_type: {t['validation_type']}  \nentity_type: {t['entity_type']}  \ndetails:  \n\t" +
                 '  \n\t'.join([f"`{d}`" for d in t['details']]) for t in failed['tests']])
            result += '\n'
        result += '\n'
    return result


def get_arguments():
    parser = argparse.ArgumentParser(description="")
    parser.add_argument('--failure_path', type=str, help="directory containing the failures file")
    parser.add_argument('--issue_path', type=str, help="target directory")
    parser.add_argument('--skip-maintainers', action='store_true', help="omit maintainer lines from the output")
    args = parser.parse_args()

    return args.failure_path, args.issue_path, args.skip_maintainers


def main():
    issue = '# Failures in automatic tests\n'
    failure_path, issue_path, skip_maintainers = get_arguments()
    components = json.load(open(failure_path, 'r'))
    issue += get_failures(components, skip_maintainers=skip_maintainers)
    t = open(issue_path, 'w')
    t.write(issue)
    t.close()
    print(issue)


if __name__ == "__main__":
    main()
