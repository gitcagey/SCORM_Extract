#!/usr/bin/env python3
"""
Extract course content from SCORM package and generate structured JSON outputs.
"""

import json
import base64
import re
from pathlib import Path
from html import unescape
from collections import defaultdict


def strip_html(html_string):
    """Remove HTML tags and decode entities"""
    if not isinstance(html_string, str):
        return str(html_string)
    text = unescape(html_string)
    text = re.sub(r'<[^>]+>', '', text)
    text = re.sub(r'<div[^>]*>', '', text)
    text = text.replace('</div>', '')
    text = re.sub(r'\s+', ' ', text)
    text = re.sub(r'\n\s*\n', '\n\n', text)
    return text.strip()


def clean_html(html_string):
    """Clean HTML by whitelisting only desired tags: strong, em, u, a, p, br, ul, ol, li"""
    if not isinstance(html_string, str):
        return str(html_string)
    
    # Decode HTML entities
    text = unescape(html_string)
    
    # Whitelist of allowed tags
    allowed_tags = {'strong', 'em', 'u', 'a', 'p', 'br', 'ul', 'ol', 'li'}
    allowed_attrs = {'href', 'target', 'rel'}  # Only for <a> tags
    
    # Remove all tags not in whitelist, but preserve their text content
    # Process from inside out: remove nested non-whitelisted tags first
    result = []
    i = 0
    while i < len(text):
        if text[i] == '<':
            # Find the end of the tag
            tag_end = text.find('>', i)
            if tag_end == -1:
                result.append(text[i:])
                break
            
            tag_content = text[i+1:tag_end]
            tag_name_match = re.match(r'^/?(\w+)', tag_content)
            
            if tag_name_match:
                tag_name = tag_name_match.group(1).lower()
                is_closing = tag_content.startswith('/')
                
                if tag_name in allowed_tags:
                    # Keep whitelisted tags, but clean attributes
                    if tag_name == 'a' and not is_closing:
                        # Extract only allowed attributes for <a> tags
                        attrs = {}
                        for attr in allowed_attrs:
                            attr_match = re.search(rf'{attr}=["\']([^"\']*)["\']', tag_content, re.IGNORECASE)
                            if attr_match:
                                attrs[attr] = attr_match.group(1)
                        if attrs:
                            attr_str = ' '.join([f'{k}="{v}"' for k, v in attrs.items()])
                            result.append(f'<{tag_name} {attr_str}>')
                        else:
                            result.append(f'<{tag_name}>')
                    elif is_closing:
                        result.append(f'</{tag_name}>')
                    else:
                        # Remove all attributes from other whitelisted tags
                        result.append(f'<{tag_name}>')
                # Skip non-whitelisted tags (don't add them, but keep their content)
            
            i = tag_end + 1
        else:
            result.append(text[i])
            i += 1
    
    text = ''.join(result)
    
    # Clean up multiple spaces/newlines
    text = re.sub(r'\s+', ' ', text)
    text = re.sub(r'\n\s*\n', '\n\n', text)
    
    return text.strip()


def extract_base64_from_jsonp(file_path):
    """Extract base64 string from JSONP file"""
    with open(file_path, 'r', encoding='utf-8') as f:
        content = f.read()
    match = re.search(r'__resolveJsonp\("course:en","([^"]+)"\)', content)
    if not match:
        raise ValueError("Could not find base64 payload in JSONP file")
    return match.group(1)


def decode_base64_to_json(base64_string):
    """Decode base64 string to JSON object"""
    decoded_bytes = base64.b64decode(base64_string)
    json_string = decoded_bytes.decode('utf-8')
    return json.loads(json_string)


def get_course_title_from_manifest(script_dir):
    """Try to get course title from manifest file"""
    import xml.etree.ElementTree as ET
    manifest_file = script_dir / "scorm_package" / "imsmanifest.xml"
    if manifest_file.exists():
        try:
            tree = ET.parse(manifest_file)
            root = tree.getroot()
            ns = {'ns': 'http://www.imsproject.org/xsd/imscp_rootv1p1p2'}
            title_elem = root.find('.//ns:title', ns)
            if title_elem is not None and title_elem.text:
                return title_elem.text.strip()
        except Exception as e:
            print(f"Could not read manifest: {e}")
    return None


def extract_questions_from_lesson(lesson, preserve_html=False):
    """Extract all knowledge check questions from a lesson"""
    questions = []
    for item in lesson.get('items', []):
        if item.get('type') == 'knowledgeCheck':
            for question_item in item.get('items', []):
                question_text = question_item.get('title', '')
                feedback_text = question_item.get('feedback', '') if question_item.get('feedback') else None
                
                if not preserve_html:
                    question_text = strip_html(question_text)
                    if feedback_text:
                        feedback_text = strip_html(feedback_text)
                
                question = {
                    'type': question_item.get('type', 'UNKNOWN'),
                    'question': question_text,
                    'answers': [],
                    'feedback': feedback_text
                }
                for answer in question_item.get('answers', []):
                    answer_text = answer.get('title', '')
                    if not preserve_html:
                        answer_text = strip_html(answer_text)
                    question['answers'].append({
                        'text': answer_text,
                        'correct': answer.get('correct', False)
                    })
                if question['question']:
                    questions.append(question)
    return questions


def create_question_scaffold(full_course_data_path):
    """Create a JSON scaffold showing all available question types"""
    with open(full_course_data_path, 'r', encoding='utf-8') as f:
        course_data = json.load(f)
    
    question_types = {}
    lessons = course_data.get('course', {}).get('lessons', [])
    
    for lesson in lessons:
        questions = extract_questions_from_lesson(lesson, preserve_html=False)
        for q in questions:
            q_type = q['type']
            if q_type not in question_types:
                question_types[q_type] = {
                    'type': q_type,
                    'example': {
                        'question': q['question'],
                        'answers': q['answers'],
                        'feedback': q.get('feedback')
                    },
                    'count': 0
                }
            question_types[q_type]['count'] += 1
    
    scaffold = {
        'available_question_types': list(question_types.values()),
        'summary': {qtype: info['count'] for qtype, info in question_types.items()}
    }
    
    return scaffold


def transform_to_course_schema(full_course_data_path, output_path, script_dir):
    """Transform full_course_data.json to course schema format with all question types"""
    with open(full_course_data_path, 'r', encoding='utf-8') as f:
        course_data = json.load(f)
    
    # Get course title
    course_title = course_data.get('course', {}).get('title', '')
    if not course_title or course_title.strip() == '':
        course_title = get_course_title_from_manifest(script_dir)
    if not course_title:
        course_title = 'Course'
    course_title = course_title.replace('\n', ' ').strip()
    
    output = {
        'courseName': course_title,
        'courseDescription': '',
        'sections': []
    }
    
    lessons = course_data.get('course', {}).get('lessons', [])
    for lesson_idx, lesson in enumerate(lessons):
        section_name = lesson.get('title', f'Lesson {lesson_idx + 1}')
        lesson_module = {
            'moduleName': section_name,
            'moduleType': 'lesson',
            'pages': []
        }
        
        # Extract all questions from this lesson (strip HTML for schema)
        section_questions = extract_questions_from_lesson(lesson, preserve_html=False)
        
        # Process lesson items to create pages (simplified - just collect content)
        current_page = None
        items = lesson.get('items', [])
        
        for item in items:
            item_type = item.get('type', '')
            variant = item.get('variant', '')
            family = item.get('family', '')
            
            # Skip navigation and knowledge checks (handled separately)
            if family in ['button', 'continue'] or item_type == 'knowledgeCheck':
                continue
            
            # Heading/Subheading creates new page
            if item_type == 'text' and variant in ['heading', 'subheading']:
                if current_page is not None and current_page['body']['content'].strip():
                    lesson_module['pages'].append(current_page)
                current_page = None
                
                heading_text = ''
                for sub_item in item.get('items', []):
                    if 'heading' in sub_item:
                        heading_text = clean_html(sub_item['heading'])
                        # Remove <strong> tags from headers (headers are already bold)
                        heading_text = heading_text.replace('<strong>', '').replace('</strong>', '')
                        break
                
                if heading_text:
                    # Use stripped version for pageName (clean text for navigation)
                    page_name = strip_html(heading_text)
                    current_page = {
                        'pageName': page_name,
                        'header': {'content': heading_text},
                        'body': {'content': ''}
                    }
                continue
            
            if current_page is None:
                current_page = {
                    'pageName': section_name,
                    'header': {'content': section_name},
                    'body': {'content': ''}
                }
            
            # Collect content and format as text
            body_parts = []
            
            # Text blocks (paragraphs)
            if item_type == 'text' and variant == 'paragraph':
                for sub_item in item.get('items', []):
                    if 'paragraph' in sub_item:
                        para_text = clean_html(sub_item['paragraph'])
                        if para_text:
                            body_parts.append(para_text)
            
            # Lists - convert to HTML format
            elif item_type == 'list':
                list_items = []
                for list_item in item.get('items', []):
                    if 'paragraph' in list_item:
                        # Clean HTML but preserve list item content
                        list_items.append(clean_html(list_item['paragraph']))
                if list_items:
                    variant = item.get('variant', 'list')
                    if variant == 'numbered':
                        # Use <ol> for numbered lists
                        list_html = '<ol>' + ''.join([f'<li>{item}</li>' for item in list_items]) + '</ol>'
                    else:
                        # Use <ul> for bulleted lists
                        list_html = '<ul>' + ''.join([f'<li>{item}</li>' for item in list_items]) + '</ul>'
                    body_parts.append(list_html)
            
            # Quotes (treated as paragraphs)
            elif item_type == 'quote':
                for quote_item in item.get('items', []):
                    if 'paragraph' in quote_item:
                        body_parts.append(strip_html(quote_item['paragraph']))
            
            # Interactive blocks (flashcards, accordions)
            elif item_type == 'interactive':
                if family == 'flashcard':
                    flashcard_texts = []
                    for card_item in item.get('items', []):
                        front = ''
                        back = ''
                        if 'front' in card_item and 'description' in card_item['front']:
                            front = strip_html(card_item['front']['description'])
                        if 'back' in card_item and 'description' in card_item['back']:
                            back = strip_html(card_item['back']['description'])
                        if front or back:
                            flashcard_texts.append(f"[INTERACTION: flashcard] Front: {front} | Back: {back}")
                    if flashcard_texts:
                        body_parts.append('<br>'.join(flashcard_texts))
                elif variant == 'accordion':
                    accordion_texts = []
                    for acc_item in item.get('items', []):
                        title = strip_html(acc_item.get('title', ''))
                        desc = strip_html(acc_item.get('description', ''))
                        if title or desc:
                            accordion_texts.append(f"[INTERACTION: accordion] Title: {title} | Description: {desc}")
                    if accordion_texts:
                        body_parts.append('<br>'.join(accordion_texts))
            
            # Add body parts to current page
            if body_parts:
                new_content = '<br>'.join(body_parts)
                if current_page['body']['content']:
                    current_page['body']['content'] += '<br>' + new_content
                else:
                    current_page['body']['content'] = new_content
        
        if current_page is not None and current_page['body']['content'].strip():
            lesson_module['pages'].append(current_page)
        elif current_page is not None and not lesson_module['pages']:
            lesson_module['pages'].append(current_page)
        
        section_modules = [lesson_module]
        
        # Create exam module with all question types
        if section_questions:
            exam_module = {
                'moduleName': f'{section_name} - Exam',
                'moduleType': 'exam',
                'questions': []
            }
            
            for question in section_questions:
                q_type = question.get('type', 'MULTIPLE_CHOICE')
                
                if q_type == 'MULTIPLE_CHOICE':
                    exam_question = {
                        'questionType': 'mc',
                        'questionText': question.get('question', ''),
                        'choices': []
                    }
                    for answer in question.get('answers', []):
                        exam_question['choices'].append({
                            'choiceText': answer.get('text', ''),
                            'isCorrect': answer.get('correct', False)
                        })
                    exam_module['questions'].append(exam_question)
                
                elif q_type == 'MULTIPLE_RESPONSE':
                    # MULTIPLE_RESPONSE is treated the same as MULTIPLE_CHOICE (both are 'mc')
                    exam_question = {
                        'questionType': 'mc',
                        'questionText': question.get('question', ''),
                        'choices': []
                    }
                    for answer in question.get('answers', []):
                        exam_question['choices'].append({
                            'choiceText': answer.get('text', ''),
                            'isCorrect': answer.get('correct', False)
                        })
                    exam_module['questions'].append(exam_question)
                
                elif q_type in ['TRUE_FALSE', 'TRUE_FALSE_QUESTION']:
                    correct_answer = None
                    for answer in question.get('answers', []):
                        if answer.get('correct'):
                            correct_answer = answer.get('text', '').lower()
                            break
                    exam_question = {
                        'questionType': 'tf',
                        'questionText': question.get('question', ''),
                        'answer': 'true' if correct_answer and 'true' in correct_answer else 'false'
                    }
                    exam_module['questions'].append(exam_question)
            
            section_modules.append(exam_module)
        
        section = {
            'sectionName': section_name,
            'modules': section_modules
        }
        output['sections'].append(section)
    
    with open(output_path, 'w', encoding='utf-8') as f:
        json.dump(output, f, indent=2, ensure_ascii=False)
    
    return output


def count_items_in_full_course_data(course_json):
    """Count items in full_course_data.json - independent of extraction logic"""
    counts = {
        'lessons': 0,
        'text_blocks': 0,
        'interactions': 0,
        'knowledge_checks': 0,
        'questions': 0,
        'lists': 0,
        'quotes': 0
    }
    
    lessons = course_json.get('course', {}).get('lessons', [])
    counts['lessons'] = len(lessons)
    
    for lesson in lessons:
        for item in lesson.get('items', []):
            item_type = item.get('type', '')
            variant = item.get('variant', '')
            family = item.get('family', '')
            
            if item_type == 'text':
                counts['text_blocks'] += len(item.get('items', []))
            elif item_type == 'list':
                counts['lists'] += 1
            elif item_type == 'quote':
                counts['quotes'] += 1
            elif item_type == 'interactive':
                if family == 'flashcard':
                    counts['interactions'] += len(item.get('items', []))
                elif variant == 'accordion':
                    counts['interactions'] += len(item.get('items', []))
            elif item_type == 'knowledgeCheck':
                counts['knowledge_checks'] += 1
                counts['questions'] += len(item.get('items', []))
    
    return counts


def count_items_in_focused_content(focused_content):
    """Count items in focused_content.json - independent of extraction logic"""
    counts = {
        'lessons': 0,
        'text_blocks': 0,
        'interactions': 0,
        'knowledge_checks': 0,
        'questions': 0,
        'lists': 0,
        'quotes': 0
    }
    
    counts['lessons'] = len(focused_content.get('lessons', []))
    
    for lesson in focused_content.get('lessons', []):
        for content_item in lesson.get('content', []):
            content_type = content_item.get('type', '')
            
            if content_type in ['heading', 'subheading', 'paragraph', 'text']:
                counts['text_blocks'] += 1
            elif content_type == 'list':
                counts['lists'] += 1
            elif content_type == 'quote':
                counts['quotes'] += 1
            elif content_type in ['flashcard', 'accordion']:
                counts['interactions'] += len(content_item.get('items', []))
            elif content_type == 'knowledge_check':
                counts['knowledge_checks'] += 1
                counts['questions'] += len(content_item.get('questions', []))
    
    return counts


def count_items_in_course_schema(schema_data):
    """Count items in course_schema.json - independent of extraction logic"""
    counts = {
        'sections': 0,
        'pages': 0,
        'exam_modules': 0,
        'questions': 0,
        'interactions_in_content': 0  # Count [INTERACTION: ...] tags in body content
    }
    
    counts['sections'] = len(schema_data.get('sections', []))
    
    for section in schema_data.get('sections', []):
        for module in section.get('modules', []):
            module_type = module.get('moduleType', '')
            
            if module_type == 'lesson':
                counts['pages'] += len(module.get('pages', []))
                # Count interactions in page body content
                for page in module.get('pages', []):
                    body_content = page.get('body', {}).get('content', '')
                    # Count [INTERACTION: ...] tags
                    interaction_count = len(re.findall(r'\[INTERACTION:', body_content))
                    counts['interactions_in_content'] += interaction_count
            
            elif module_type == 'exam':
                counts['exam_modules'] += 1
                counts['questions'] += len(module.get('questions', []))
    
    return counts


def validate_extraction(full_course_data_path, focused_content_path, course_schema_path):
    """Validate that no items are lost during extraction"""
    with open(full_course_data_path, 'r', encoding='utf-8') as f:
        full_data = json.load(f)
    with open(focused_content_path, 'r', encoding='utf-8') as f:
        focused_data = json.load(f)
    with open(course_schema_path, 'r', encoding='utf-8') as f:
        schema_data = json.load(f)
    
    full_counts = count_items_in_full_course_data(full_data)
    focused_counts = count_items_in_focused_content(focused_data)
    schema_counts = count_items_in_course_schema(schema_data)
    
    issues = []
    if full_counts['lessons'] != focused_counts['lessons']:
        issues.append(f"Lessons: {full_counts['lessons']} → {focused_counts['lessons']}")
    if full_counts['text_blocks'] != focused_counts['text_blocks']:
        issues.append(f"Text blocks: {full_counts['text_blocks']} → {focused_counts['text_blocks']}")
    if full_counts['interactions'] != focused_counts['interactions']:
        issues.append(f"Interactions: {full_counts['interactions']} → {focused_counts['interactions']}")
    if full_counts['questions'] != focused_counts['questions']:
        issues.append(f"Questions: {full_counts['questions']} → {focused_counts['questions']}")
    if full_counts['questions'] != schema_counts['questions']:
        issues.append(f"Schema questions: {full_counts['questions']} → {schema_counts['questions']}")
    if full_counts['interactions'] != schema_counts['interactions_in_content']:
        issues.append(f"Schema interactions: {full_counts['interactions']} → {schema_counts['interactions_in_content']}")
    
    if issues:
        print("\n⚠️  Validation Issues:")
        for issue in issues:
            print(f"  {issue}")
        return False
    else:
        print("\n✅ All items preserved")
        return True


def extract_focused_content(course_json, preserve_html=True):
    """Extract focused content - only the stuff we care about, with HTML preserved"""
    course_title = course_json.get('course', {}).get('title', 'Course')
    
    output = {
        'course_title': course_title,
        'lessons': []
    }
    
    lessons = course_json.get('course', {}).get('lessons', [])
    for idx, lesson in enumerate(lessons):
        lesson_data = {
            'lesson_number': idx + 1,
            'title': lesson.get('title', ''),
            'content': []
        }
        
        for item in lesson.get('items', []):
            item_type = item.get('type', '')
            variant = item.get('variant', '')
            family = item.get('family', '')
            
            # Text blocks (heading, subheading, paragraph) - preserve HTML
            if item_type == 'text':
                for sub_item in item.get('items', []):
                    content_item = {}
                    if 'heading' in sub_item:
                        content_item['heading'] = sub_item['heading'] if preserve_html else strip_html(sub_item['heading'])
                    if 'subheading' in sub_item:
                        content_item['subheading'] = sub_item['subheading'] if preserve_html else strip_html(sub_item['subheading'])
                    if 'paragraph' in sub_item:
                        content_item['paragraph'] = sub_item['paragraph'] if preserve_html else strip_html(sub_item['paragraph'])
                    if content_item:
                        content_item['type'] = variant or 'text'
                        lesson_data['content'].append(content_item)
            
            # List blocks
            elif item_type == 'list':
                list_items = []
                for list_item in item.get('items', []):
                    if 'paragraph' in list_item:
                        text = list_item['paragraph'] if preserve_html else strip_html(list_item['paragraph'])
                        list_items.append(text)
                if list_items:
                    lesson_data['content'].append({
                        'type': 'list',
                        'variant': variant or 'list',
                        'items': list_items
                    })
            
            # Quote blocks
            elif item_type == 'quote':
                quotes = []
                for quote_item in item.get('items', []):
                    quote = {}
                    if 'paragraph' in quote_item:
                        quote['text'] = quote_item['paragraph'] if preserve_html else strip_html(quote_item['paragraph'])
                    if 'name' in quote_item and quote_item['name']:
                        quote['author'] = quote_item['name']
                    if quote:
                        quotes.append(quote)
                if quotes:
                    lesson_data['content'].append({
                        'type': 'quote',
                        'items': quotes
                    })
            
            # Interactive blocks (flashcards, accordions)
            elif item_type == 'interactive':
                if family == 'flashcard':
                    flashcards = []
                    for card_item in item.get('items', []):
                        flashcard = {}
                        if 'front' in card_item and 'description' in card_item['front']:
                            flashcard['front'] = card_item['front']['description'] if preserve_html else strip_html(card_item['front']['description'])
                        if 'back' in card_item and 'description' in card_item['back']:
                            flashcard['back'] = card_item['back']['description'] if preserve_html else strip_html(card_item['back']['description'])
                        if flashcard:
                            flashcards.append(flashcard)
                    if flashcards:
                        lesson_data['content'].append({
                            'type': 'flashcard',
                            'items': flashcards
                        })
                elif variant == 'accordion':
                    accordion_items = []
                    for acc_item in item.get('items', []):
                        accordion_item = {}
                        if 'title' in acc_item:
                            accordion_item['title'] = acc_item['title'] if preserve_html else strip_html(acc_item['title'])
                        if 'description' in acc_item:
                            accordion_item['description'] = acc_item['description'] if preserve_html else strip_html(acc_item['description'])
                        if accordion_item:
                            accordion_items.append(accordion_item)
                    if accordion_items:
                        lesson_data['content'].append({
                            'type': 'accordion',
                            'items': accordion_items
                        })
            
            # Knowledge checks - preserve HTML
            elif item_type == 'knowledgeCheck':
                questions = []
                for question_item in item.get('items', []):
                    question_text = question_item.get('title', '')
                    feedback_text = question_item.get('feedback', '') if question_item.get('feedback') else None
                    
                    if not preserve_html:
                        question_text = strip_html(question_text)
                        if feedback_text:
                            feedback_text = strip_html(feedback_text)
                    
                    question = {
                        'type': question_item.get('type', 'UNKNOWN'),
                        'question': question_text,
                        'answers': [],
                        'feedback': feedback_text
                    }
                    for answer in question_item.get('answers', []):
                        answer_text = answer.get('title', '')
                        if not preserve_html:
                            answer_text = strip_html(answer_text)
                        question['answers'].append({
                            'text': answer_text,
                            'correct': answer.get('correct', False)
                        })
                    if question['question']:
                        questions.append(question)
                if questions:
                    lesson_data['content'].append({
                        'type': 'knowledge_check',
                        'questions': questions
                    })
        
        output['lessons'].append(lesson_data)
    
    return output


def main():
    script_dir = Path(__file__).parent
    locales_file = script_dir / "scorm_package" / "scormcontent" / "locales" / "en.js"
    output_dir = script_dir / "extracted_content"
    
    if not locales_file.exists():
        print(f"Error: Could not find {locales_file}")
        return
    
    print(f"Reading {locales_file}...")
    
    # Extract and decode
    base64_string = extract_base64_from_jsonp(locales_file)
    print("Decoding course data...")
    course_json = decode_base64_to_json(base64_string)
    
    # Create output directory
    output_dir.mkdir(exist_ok=True)
    
    # Save full course data JSON (raw, unmodified)
    full_json_path = output_dir / "full_course_data.json"
    print(f"Writing full course data JSON to {full_json_path}...")
    with open(full_json_path, 'w', encoding='utf-8') as f:
        json.dump(course_json, f, indent=2, ensure_ascii=False)
    
    # Extract focused content with HTML preserved
    print("\nExtracting focused content with HTML preserved...")
    focused_content = extract_focused_content(course_json, preserve_html=True)
    focused_path = output_dir / "focused_content.json"
    with open(focused_path, 'w', encoding='utf-8') as f:
        json.dump(focused_content, f, indent=2, ensure_ascii=False)
    print(f"Writing focused content to {focused_path}...")
    
    # Create question type scaffold
    print("\nCreating question type scaffold...")
    scaffold = create_question_scaffold(full_json_path)
    scaffold_path = output_dir / "question_types_scaffold.json"
    with open(scaffold_path, 'w', encoding='utf-8') as f:
        json.dump(scaffold, f, indent=2, ensure_ascii=False)
    print(f"Question types found: {scaffold['summary']}")
    
    # Transform to course schema (MULTIPLE_RESPONSE treated as 'mc')
    print("\nTransforming to course schema...")
    schema_path = output_dir / "course_schema.json"
    transform_to_course_schema(full_json_path, schema_path, script_dir)
    print(f"Writing course schema to {schema_path}...")
    
    # Validate extraction
    is_valid = validate_extraction(full_json_path, focused_path, schema_path)
    
    print("\n" + "="*60)
    print("Extraction Complete!")
    print("="*60)
    print(f"\nOutput files:")
    print(f"  - full_course_data.json (Complete raw course structure)")
    print(f"  - focused_content.json (Focused content with HTML preserved)")
    print(f"  - question_types_scaffold.json (Available question types)")
    print(f"  - course_schema.json (Course schema - MULTIPLE_RESPONSE as 'mc')")
    
    if not is_valid:
        print("\n⚠️  WARNING: Some items may have been lost during extraction!")
        print("   Please review the validation output above.")


if __name__ == "__main__":
    main()
